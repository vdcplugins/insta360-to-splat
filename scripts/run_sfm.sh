#!/bin/bash
# Step 2 of 3: work out where the camera was for every image (COLMAP).
#
# Usage: bash scripts/run_sfm.sh <scene_dir>
#   <scene_dir> must contain images/ from extract_sharp.py.
#
# Runs on the CPU, which is what a Mac has for this job. Settings that matter:
#   - one shared PINHOLE camera (every image is the same synthetic view size)
#   - incremental mapper with relaxed thresholds, no rig constraint
#   - matching uses a chosen pair list (scripts/make_pairs.py): each frame
#     against near AND far frames in time, only between views that face
#     similar directions; plus loop detection on long or multi-clip scenes
#
# Environment overrides:
#   MATCHER=pairs|exhaustive|sequential   matching strategy (default pairs)
#   FEATURES=8192                         SIFT features per image
#   PAIR_ANGLE=70                         max degrees between paired views
#   KEEP_FEATURES=1                       resume: reuse features already found
set -e
set -o pipefail
. "$(dirname "$0")/common.sh"
need_tool COLMAP "$COLMAP"

SCENE="${1:?usage: run_sfm.sh <scene_dir>}"
cd "$SCENE"
[ -d images ] || { echo "ERROR: no images/ in $SCENE. Run the extract step first." >&2; exit 1; }

N=$(ls images | wc -l | tr -d ' ')
VPF=$(sed -n 's/.*"views_per_frame": *\([0-9]*\).*/\1/p' extract.json 2>/dev/null | head -1)
VPF=${VPF:-16}
FEATURES="${FEATURES:-8192}"
FRAMES=$(( N / VPF ))
MATCHER="${MATCHER:-pairs}"
echo "COLMAP: $COLMAP"
echo "$N images, $VPF views per frame, matcher: $MATCHER, features: $FEATURES"

# GPU switches were renamed in COLMAP 3.12+.
if colmap_has feature_extractor FeatureExtraction.use_gpu; then
  FE_GPU="--FeatureExtraction.use_gpu 0"; FM_GPU="--FeatureMatching.use_gpu 0"
else
  FE_GPU="--SiftExtraction.use_gpu 0"; FM_GPU="--SiftMatching.use_gpu 0"
fi

# COLMAP's default CPU matcher crashes with some faiss versions (seen with
# COLMAP 4.2.1 + faiss 1.16.1 from Homebrew). Brute force does not use faiss.
if colmap_has matches_importer SiftMatching.cpu_brute_force_matcher; then
  FM_GPU="$FM_GPU --SiftMatching.cpu_brute_force_matcher 1"
fi

# KEEP_FEATURES=1 reuses features already in the database after a failed run.
[ "${KEEP_FEATURES:-0}" = 1 ] || rm -f database.db database.db-shm database.db-wal
rm -rf sparse

stamp "finding features"
"$COLMAP" feature_extractor \
  --database_path database.db \
  --image_path images \
  --ImageReader.camera_model PINHOLE \
  --ImageReader.single_camera 1 \
  --SiftExtraction.max_num_features "$FEATURES" \
  $FE_GPU 2>&1 | awk '/ERROR|WARN|Elapsed/ { print; fflush() }' 

# Keep the log readable: one progress line in every 25, plus anything alarming.
quiet() { awk '/ERROR|WARN|Elapsed|terminating|Check failed/ { print; fflush(); next }
               /Processing image|Matching block|Indexing image|Processing block/ { n++; if (n % 25 == 0) { print "    ... " $0; fflush() } }'; }

stamp "matching images ($MATCHER)"
if [ "$MATCHER" = "exhaustive" ]; then
  "$COLMAP" exhaustive_matcher --database_path database.db $FM_GPU 2>&1 | quiet
elif [ "$MATCHER" = "sequential" ]; then
  "$COLMAP" sequential_matcher --database_path database.db $FM_GPU \
      --SequentialMatching.overlap $(( VPF * 3 )) 2>&1 | quiet
else
  # Chosen pairs: near and far frames in time, views facing similar ways.
  run_py "$REPO/scripts/make_pairs.py" .
  "$COLMAP" matches_importer --database_path database.db $FM_GPU \
      --match_list_path pairs.txt --match_type pairs 2>&1 | quiet
  # Long walks and multi-clip scenes: also look for places seen twice, so a
  # loop joins up and separate clips connect.
  NCLIPS=$(ls images | cut -d_ -f1 | sort -u | wc -l | tr -d ' ')
  if [ "$FRAMES" -gt 70 ] || [ "$NCLIPS" -gt 1 ]; then
    stamp "looking for revisited places"
    LOOP="--SequentialMatching.loop_detection 1
          --SequentialMatching.loop_detection_period $VPF
          --SequentialMatching.loop_detection_num_images 40"
    [ -n "${VOCAB_TREE:-}" ] && LOOP="$LOOP --SequentialMatching.vocab_tree_path $VOCAB_TREE"
    if ! "$COLMAP" sequential_matcher --database_path database.db $FM_GPU \
          --SequentialMatching.overlap 1 --SequentialMatching.quadratic_overlap 0 \
          $LOOP 2>&1 | quiet; then
      echo "WARNING: loop detection failed; continuing without it."
    fi
  fi
fi

stamp "solving camera positions"
mkdir -p sparse
"$COLMAP" mapper \
  --database_path database.db \
  --image_path images \
  --output_path sparse \
  --Mapper.init_min_tri_angle 4 \
  --Mapper.tri_min_angle 0.75 \
  --Mapper.abs_pose_min_num_inliers 15 \
  --Mapper.min_num_matches 10 2>&1 \
  | awk '/Registering image #/ { n++; if (n % 50 == 0) { print "    ... " n " images placed"; fflush() } next }
         /Elapsed|ERROR/ { print; fflush() }' 

stamp "result"
best=""; bestn=-1
for d in sparse/*/; do
  [ -d "$d" ] || continue
  info=$("$COLMAP" model_analyzer --path "$d" 2>&1)
  # grep [0-9]+$ : end of line, so the log's date stamp is not picked up
  n=$(echo "$info" | grep -i "Registered images" | grep -oE "[0-9]+$" | head -1); n=${n:-0}
  err=$(echo "$info" | grep -i "Mean reprojection error" | grep -oE "[0-9.]+px" | head -1)
  echo "  part $d: $n images placed, error ${err:-?}"
  if [ "$n" -gt "$bestn" ]; then bestn=$n; best=$d; fi
done
if [ -z "$best" ] || [ "$bestn" -le 0 ]; then
  echo "SFM_RESULT registered=0 total=$N percent=0"
  echo "ERROR: COLMAP could not place any images." >&2
  exit 2
fi
PCT=$(( bestn * 100 / N ))
echo "$best" > sparse/best.txt
echo "SFM_RESULT registered=$bestn total=$N percent=$PCT best=$best"
