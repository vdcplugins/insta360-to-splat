#!/bin/bash
# Step 2 of 3: work out where the camera was for every image (COLMAP).
#
# Usage: bash scripts/run_sfm.sh <scene_dir>
#   <scene_dir> must contain images/ from extract_sharp.py.
#
# Runs on the CPU, which is what a Mac has for this job. Settings that matter:
#   - one shared PINHOLE camera (every image is the same synthetic view size)
#   - incremental mapper with relaxed thresholds, no rig constraint
#   - small jobs: every image is compared with every other (most thorough)
#     large jobs: each image is compared with its neighbours in time, plus
#     loop detection so a walk that returns to its start joins up
#
# Environment overrides:
#   MATCHER=exhaustive|sequential   force the matching strategy
#   FEATURES=8192                   SIFT features per image
#   EXHAUSTIVE_MAX=500              image count at or below which exhaustive is used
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
EXHAUSTIVE_MAX="${EXHAUSTIVE_MAX:-500}"
if [ -z "${MATCHER:-}" ]; then
  if [ "$N" -le "$EXHAUSTIVE_MAX" ]; then MATCHER=exhaustive; else MATCHER=sequential; fi
fi
echo "COLMAP: $COLMAP"
echo "$N images, $VPF views per frame, matcher: $MATCHER, features: $FEATURES"

# GPU switches were renamed in COLMAP 3.12+.
if colmap_has feature_extractor FeatureExtraction.use_gpu; then
  FE_GPU="--FeatureExtraction.use_gpu 0"; FM_GPU="--FeatureMatching.use_gpu 0"
else
  FE_GPU="--SiftExtraction.use_gpu 0"; FM_GPU="--SiftMatching.use_gpu 0"
fi

rm -f database.db database.db-shm database.db-wal
rm -rf sparse

stamp "finding features"
"$COLMAP" feature_extractor \
  --database_path database.db \
  --image_path images \
  --ImageReader.camera_model PINHOLE \
  --ImageReader.single_camera 1 \
  --SiftExtraction.max_num_features "$FEATURES" \
  $FE_GPU 2>&1 | grep -v -E "^$|Processed file|Name:|Dimensions:|Camera:|Focal Length:|Features:" || true

stamp "matching images ($MATCHER)"
if [ "$MATCHER" = "exhaustive" ]; then
  "$COLMAP" exhaustive_matcher --database_path database.db $FM_GPU 2>&1
else
  # Neighbours in time: the rest of this frame's views plus the next 2 frames.
  OVERLAP=$(( VPF * 3 ))
  LOOP=""
  if colmap_has sequential_matcher SequentialMatching.loop_detection; then
    # Check a frame for a revisit about once per frame of video.
    LOOP="--SequentialMatching.loop_detection 1
          --SequentialMatching.loop_detection_period $VPF
          --SequentialMatching.loop_detection_num_images 40"
    if [ -n "${VOCAB_TREE:-}" ]; then
      LOOP="$LOOP --SequentialMatching.vocab_tree_path $VOCAB_TREE"
    fi
  fi
  if ! "$COLMAP" sequential_matcher --database_path database.db $FM_GPU \
        --SequentialMatching.overlap "$OVERLAP" \
        --SequentialMatching.quadratic_overlap 0 $LOOP 2>&1; then
    echo "WARNING: matching with loop detection failed, retrying without it."
    "$COLMAP" sequential_matcher --database_path database.db $FM_GPU \
        --SequentialMatching.overlap "$OVERLAP" \
        --SequentialMatching.quadratic_overlap 0 2>&1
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
  --Mapper.min_num_matches 10 2>&1 | grep -E "Registering image #|Elapsed|ERROR|WARN" \
  | awk '/Registering image/ { n++; if (n % 50 == 0) print "    ... " n " images placed"; next } { print }' || true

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
