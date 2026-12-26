#!/bin/bash
# Step 3 of 3: train the Gaussian splat (Brush) from the solved camera positions.
#
# Usage: bash scripts/run_train.sh <scene_dir> [steps]
#   Run after run_sfm.sh. Default 30000 steps.
#
# Environment overrides:
#   MAX_RES=1920     longest image side Brush loads (lower it if memory runs out)
#   BRUSH_ARGS=...   extra flags passed straight to Brush
set -e
set -o pipefail
. "$(dirname "$0")/common.sh"
need_tool COLMAP "$COLMAP"
need_tool Brush "$BRUSH"

SCENE="${1:?usage: run_train.sh <scene_dir> [steps]}"
STEPS="${2:-30000}"
cd "$SCENE"
NAME="$(basename "$PWD")"
echo "COLMAP: $COLMAP"
echo "Brush:  $BRUSH"

best="$(cat sparse/best.txt 2>/dev/null || true)"
[ -n "$best" ] && [ -d "$best" ] || {
  echo "ERROR: no solved camera positions in $SCENE. Run run_sfm.sh first." >&2; exit 1; }

stamp "preparing training folder"
rm -rf recon
"$COLMAP" image_undistorter \
  --image_path images \
  --input_path "$best" \
  --output_path recon \
  --output_type COLMAP 2>&1 | tail -2
# Brush expects the model in sparse/0
if [ -d recon/sparse ] && [ ! -d recon/sparse/0 ]; then
  mkdir -p recon/sparse/0
  mv recon/sparse/*.bin recon/sparse/0/ 2>/dev/null || true
fi

# Masks (the camera holder, the cone under the camera): Brush ignores the
# black parts of recon/masks/<image name>.png while training.
rm -rf recon/masks
if [ -d masks ] && [ -n "$(ls masks 2>/dev/null | head -1)" ]; then
  mkdir -p recon/masks
  for m in masks/*.png; do
    b="$(basename "$m" .png)"          # v01_f00001_s00.jpg
    [ -f "recon/images/$b" ] && cp "$m" "recon/masks/${b%.*}.png"
  done
  echo "masks: $(ls recon/masks | wc -l | tr -d ' ') copied for training"
fi

# Flag names differ between Brush versions; ask the binary.
HELP="$("$BRUSH" --help 2>&1 || true)"
if echo "$HELP" | grep -q -- "--total-train-iters"; then STEPFLAG="--total-train-iters"
else STEPFLAG="--total-steps"; fi
EVERY=5000; [ "$STEPS" -lt 5000 ] && EVERY="$STEPS"

stamp "training $STEPS steps"
mkdir -p output
OUT="$PWD/output"
"$BRUSH" "$PWD/recon" \
  $STEPFLAG "$STEPS" \
  --export-every "$EVERY" \
  --export-path "$OUT" \
  --export-name "splat_{iter}.ply" \
  --max-resolution "${MAX_RES:-1920}" \
  ${BRUSH_ARGS:-} 2>&1 | tr '\r' '\n' | awk 'NF && (NR % 40 == 1 || /rror|xport|arn/)'

final="$(ls -t output/splat_*.ply 2>/dev/null | head -1)"
[ -n "$final" ] || { echo "ERROR: Brush finished without writing a splat." >&2; exit 2; }
cp "$final" "$NAME.ply"
stamp "done"
echo "TRAIN_RESULT splat=$PWD/$NAME.ply"
