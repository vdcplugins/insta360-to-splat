#!/bin/bash
# Step 2 of 3: work out where the camera was for every image (COLMAP).
#
# Usage: bash scripts/run_sfm.sh <scene_dir>
#   <scene_dir> must contain images/ from extract_sharp.py.
#
# Settings that matter:
#   - the camera is known exactly (synthetic views), so it is given to COLMAP
#     and held fixed
#   - incremental mapper with relaxed thresholds
#   - rig lock: when the camera's lens shape is known (scripts/lenses.json),
#     the views cut from one moment are solved as one rigid unit. Fewer
#     unknowns, no ghosting, several times faster. RIG=0 turns it off.
#   - if the scene has masks/ (the camera holder), those pixels are skipped
#   - with an NVIDIA card (CUDA build of COLMAP): every image is matched
#     against every other, the most thorough option
#   - on the CPU (a Mac), when the video carries gyroscope data: the camera
#     recorded which way every view faced, so only views that could show the
#     same thing are compared (scripts/gyro_pairs.py)
#   - on the CPU without gyroscope data: each image is matched against the
#     next two frames' views, then against the images that LOOK most similar
#     anywhere in the scene (vocabulary-tree search)
#
# Environment overrides:
#   SPLAT_GPU=auto|1|0                    use the GPU for features and matching
#   MATCHER=exhaustive|gyro|retrieval     matching strategy
#   FEATURES=8192                         SIFT features per image
#   SIMILAR=40                            similar images searched per image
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
FRAMES=$(( N / VPF ))

# GPU: COLMAP's fast path needs CUDA (NVIDIA). auto = use it when this build has it.
GPU="${SPLAT_GPU:-auto}"
if [ "$GPU" = "auto" ]; then
  if "$COLMAP" -h 2>&1 | grep -qi "with CUDA"; then GPU=1; else GPU=0; fi
fi
if [ "$GPU" = 1 ]; then DEF_MATCHER=exhaustive; DEF_FEATURES=16384
else DEF_MATCHER=gyro; DEF_FEATURES=8192; fi
[ "$N" -gt 2500 ] && DEF_MATCHER=gyro
MATCHER="${MATCHER:-$DEF_MATCHER}"
FEATURES="${FEATURES:-$DEF_FEATURES}"
echo "COLMAP: $COLMAP"
echo "$N images ($FRAMES frames x $VPF views), GPU: $GPU, matcher: $MATCHER, features: $FEATURES"

# GPU switches were renamed in COLMAP 3.12+.
if colmap_has feature_extractor FeatureExtraction.use_gpu; then
  FE_GPU="--FeatureExtraction.use_gpu $GPU"; FM_GPU="--FeatureMatching.use_gpu $GPU"
else
  FE_GPU="--SiftExtraction.use_gpu $GPU"; FM_GPU="--SiftMatching.use_gpu $GPU"
fi

# The views are synthetic, so the camera is known exactly: focal length from
# the view size and field of view, centre in the middle. Telling COLMAP this
# (and holding it fixed) matters a great deal; left to guess, it starts from a
# focal length more than twice too long and the reconstruction falls apart.
SIZE=$(sed -n 's/.*"size": *\([0-9]*\).*/\1/p' extract.json 2>/dev/null | head -1)
HFOV=$(sed -n 's/.*"hfov": *\([0-9.]*\).*/\1/p' extract.json 2>/dev/null | head -1)
CAM=""; FIXCAM=""
if [ -n "$SIZE" ] && [ -n "$HFOV" ]; then
  FOCAL=$(awk -v s="$SIZE" -v h="$HFOV" 'BEGIN { a = h / 2 * 3.14159265358979 / 180; printf "%.3f", (s / 2) / (sin(a) / cos(a)) }')
  HALF=$(awk -v s="$SIZE" 'BEGIN { printf "%.1f", s / 2 }')
  CAM="--ImageReader.camera_params $FOCAL,$FOCAL,$HALF,$HALF"
  FIXCAM="--Mapper.ba_refine_focal_length 0 --Mapper.ba_refine_extra_params 0"
  echo "camera: ${SIZE}px views, ${HFOV} degree field of view, focal length $FOCAL px (fixed)"
fi

# Masks hide the camera holder: masks/<image name>.png, black = skip.
MASK=""
if [ -d masks ] && [ -n "$(ls masks 2>/dev/null | head -1)" ]; then
  MASK="--ImageReader.mask_path masks"
  echo "masks: $(ls masks | wc -l | tr -d ' ') images have hidden areas"
fi

# COLMAP's default CPU matcher crashes with some faiss versions (seen on a Mac
# with COLMAP 4.2.1 + faiss 1.16.1 from Homebrew). Brute force does not use faiss.
if [ "$GPU" != 1 ] && colmap_has sequential_matcher SiftMatching.cpu_brute_force_matcher; then
  FM_GPU="$FM_GPU --SiftMatching.cpu_brute_force_matcher 1"
fi

# KEEP_FEATURES=1 reuses features already in the database after a failed run.
[ "${KEEP_FEATURES:-0}" = 1 ] || rm -f database.db database.db-shm database.db-wal
rm -rf sparse rigimg rigmask rig.json

# Rig lock: same pictures, arranged one folder per view direction.
IMG=images; CAMS="--ImageReader.single_camera 1"; RIGMAP=""; USE_RIG=0
if [ "${RIG:-1}" != 0 ] && colmap_has mapper Mapper.ba_refine_sensor_from_rig \
   && run_py "$REPO/scripts/rig.py" prepare .; then
  USE_RIG=1; IMG=rigimg
  CAMS="--ImageReader.single_camera_per_folder 1"
  RIGMAP="--Mapper.ba_refine_sensor_from_rig 0"
  [ -n "$MASK" ] && MASK="--ImageReader.mask_path rigmask"
fi

stamp "finding features"
"$COLMAP" feature_extractor \
  --database_path database.db \
  --image_path "$IMG" \
  --ImageReader.camera_model PINHOLE \
  $CAMS $CAM $MASK \
  --SiftExtraction.max_num_features "$FEATURES" \
  $FE_GPU 2>&1 | awk '/ERROR|WARN|Elapsed/ { print; fflush() }' 

if [ "$USE_RIG" = 1 ]; then
  "$COLMAP" rig_configurator --database_path database.db --rig_config_path rig.json 2>&1 \
    | awk '/ERROR|WARN/ { print; fflush() }'
fi

# Keep the log readable: one progress line in every 25, plus anything alarming.
quiet() { awk '/ERROR|WARN|Elapsed|terminating|Check failed/ { print; fflush(); next }
               /Processing image|Matching block|Indexing image|Processing block/ { n++; if (n % 5 == 0) { print "    ... " $0; fflush() } }'; }

if [ "$MATCHER" = "gyro" ]; then
  PAIRARG=""; [ "$USE_RIG" = 1 ] && PAIRARG="--rig"
  run_py "$REPO/scripts/gyro_pairs.py" . $PAIRARG || MATCHER=retrieval
fi

stamp "matching images ($MATCHER)"
if [ "$MATCHER" = "gyro" ]; then
  "$COLMAP" matches_importer --database_path database.db $FM_GPU \
      --match_list_path pairs.txt --match_type pairs 2>&1 | quiet
elif [ "$MATCHER" = "exhaustive" ]; then
  "$COLMAP" exhaustive_matcher --database_path database.db $FM_GPU 2>&1 | quiet
else
  # Nearest in time: the rest of this frame's views and the next two frames.
  "$COLMAP" sequential_matcher --database_path database.db $FM_GPU \
      --SequentialMatching.overlap $( [ "$USE_RIG" = 1 ] && echo 3 || echo $(( VPF * 3 )) ) \
      --SequentialMatching.quadratic_overlap 0 2>&1 | quiet
  # Most similar anywhere: finds overlapping views the time order misses,
  # joins loops, and connects separate clips.
  stamp "matching similar-looking images"
  VT=""; [ -n "${VOCAB_TREE:-}" ] && VT="--VocabTreeMatching.vocab_tree_path $VOCAB_TREE"
  if ! "$COLMAP" vocab_tree_matcher --database_path database.db $FM_GPU \
        --VocabTreeMatching.num_images "${SIMILAR:-40}" $VT 2>&1 | quiet; then
    echo "WARNING: similar-image matching failed; continuing with time-order matches only."
  fi
fi

stamp "solving camera positions"
mkdir -p sparse
"$COLMAP" mapper \
  --database_path database.db \
  --image_path "$IMG" \
  --output_path sparse \
  --Mapper.init_min_tri_angle 4 \
  --Mapper.tri_min_angle 0.75 \
  --Mapper.abs_pose_min_num_inliers 15 \
  --Mapper.min_num_matches 10 $FIXCAM $RIGMAP 2>&1 \
  | awk '/Registering image #/ { n++; if (n % 50 == 0) { print "    ... " n " images placed"; fflush() } next }
         /Elapsed|ERROR/ { print; fflush() }' 

if [ "$USE_RIG" = 1 ]; then      # back to the ordinary picture names
  for d in sparse/*/; do [ -f "$d/images.bin" ] && run_py "$REPO/scripts/rig.py" flatten "$d"; done
  rm -rf rigimg rigmask
fi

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
