#!/bin/bash
# Turn Insta360 360-degree video into a 3D Gaussian splat. One command.
#
#   ./make-splat.sh <scene-name> [video ...]
#
# With no videos listed, every video in inbox/ is used. All the videos given
# should show the SAME place; they are combined into one splat.
#
# Options (before or after the name):
#   --quick      fast, rough preview (about a quarter of the time)
#   --best       more frames and detail, much slower
#   --redo       start over, ignoring finished stages
#   --overhead   the camera was on a pole above everyone's head (outdoors,
#                big spaces); the default assumes it was hand-held indoors
#   --show-me    do not hide the person holding the camera
#   --hide-everyone  hide every person, not only the one holding the camera
#   --no-low-views   leave out downward views
#
# The person holding the camera is found and hidden automatically. Framed
# photos and portraits in the room are left alone.
#
# Stages already finished are skipped, so the same command resumes after an
# interruption. Everything lands in scenes/<scene-name>/, and the finished
# splat is scenes/<scene-name>/<scene-name>.ply
set -e
set -o pipefail
cd "$(dirname "$0")"
. scripts/common.sh

RATE=2; MAXF=200; SIZE=1200; STEPS=30000; FEATS=""
REDO=0; EXTRA=""; NAME=""; VIDEOS=(); HIDE=pilot
for a in "$@"; do
  case "$a" in
    --quick) RATE=1; MAXF=80; SIZE=1000; STEPS=7000; FEATS=4096 ;;
    --best)  RATE=3; MAXF=400; SIZE=1400; STEPS=30000 ;;
    --redo)  REDO=1 ;;
    --no-low-views) EXTRA="$EXTRA --no-low-views" ;;
    --overhead)  EXTRA="$EXTRA --scene overhead" ;;
    --show-me)   HIDE=none ;;
    --hide-everyone) HIDE=everyone ;;
    -h|--help) sed -n '2,24p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    -*) echo "unknown option: $a" >&2; exit 1 ;;
    *) if [ -z "$NAME" ]; then NAME="$a"; else VIDEOS+=("$a"); fi ;;
  esac
done
[ -n "$NAME" ] || { sed -n '2,24p' "$0" | sed 's/^# \{0,1\}//'; exit 1; }
case "$NAME" in */*|*.insv|*.mp4|*.INSV|*.MP4)
  echo "ERROR: the first argument is a short name for the place (for example: farmhouse), not a file." >&2; exit 1 ;;
esac

if [ ${#VIDEOS[@]} -eq 0 ]; then
  shopt -s nullglob nocaseglob
  for f in inbox/*.insv inbox/*.mp4 inbox/*.mov; do
    case "$(basename "$f")" in LRV_*|lrv_*) continue ;; esac
    VIDEOS+=("$f")
  done
  shopt -u nullglob nocaseglob
fi
[ ${#VIDEOS[@]} -gt 0 ] || {
  echo "ERROR: no videos. Put the .insv files in the inbox folder, or list them after the name." >&2; exit 1; }

command -v ffmpeg >/dev/null 2>&1 || { echo "ERROR: ffmpeg is not installed. Run ./setup.sh first." >&2; exit 1; }
need_tool COLMAP "$COLMAP"
need_tool Brush "$BRUSH"

SCENE="scenes/$NAME"
[ "$REDO" = 1 ] && rm -rf "$SCENE"
mkdir -p "$SCENE"
LOG="$SCENE/log.txt"
exec > >(tee -a "$LOG") 2>&1

# Macs with 8 GB of memory need a lighter training load.
if [ "$(uname -s)" = "Darwin" ]; then
  MEM_GB=$(( $(sysctl -n hw.memsize 2>/dev/null || echo 0) / 1073741824 ))
  if [ "$MEM_GB" -gt 0 ] && [ "$MEM_GB" -le 8 ]; then
    export MAX_RES="${MAX_RES:-1000}"
    export BRUSH_ARGS="${BRUSH_ARGS:---max-splats 3000000}"
    LOWMEM=1
  fi
fi

T0=$(date +%s)
echo "##### make-splat: $NAME  ($(date))"
echo "videos: ${VIDEOS[*]}"
[ -n "${MEM_GB:-}" ] && echo "memory: ${MEM_GB} GB${LOWMEM:+  (training load reduced to fit)}"

if [ -f "$SCENE/extract.json" ]; then
  echo "[1/3] frames already extracted, skipping"
else
  stamp "[1/3] picking sharp frames"
  run_py scripts/extract_sharp.py "${VIDEOS[@]}" --out "$SCENE" \
    --rate "$RATE" --max-frames "$MAXF" --size "$SIZE" $EXTRA ${EXTRACT_ARGS:-}
fi

# Hide the person holding the camera, so they do not end up in the splat as
# a ghost. The first run downloads the detector (a few minutes, once).
if [ "$HIDE" = none ] || [ -f "$SCENE/people.json" ] || [ -f "$SCENE/sparse/best.txt" ]; then
  :
else
  stamp "[1/3] finding and hiding the person holding the camera"
  PEOPLE_ARGS=""; [ "$HIDE" = everyone ] && PEOPLE_ARGS="--everyone"
  if ! run_py scripts/mask_people.py "$SCENE" $PEOPLE_ARGS; then
    echo "WARNING: could not hide the camera holder; carrying on without. They may show up in the splat."
  fi
fi

if [ -f "$SCENE/sparse/best.txt" ]; then
  echo "[2/3] camera positions already solved, skipping"
else
  stamp "[2/3] solving camera positions (the slow part)"
  [ -n "$FEATS" ] && export FEATURES="$FEATS"
  bash scripts/run_sfm.sh "$SCENE"
fi

if [ -f "$SCENE/$NAME.ply" ]; then
  echo "[3/3] splat already trained, skipping"
else
  stamp "[3/3] training the splat"
  bash scripts/run_train.sh "$SCENE" "$STEPS"
fi

MIN=$(( ($(date +%s) - T0) / 60 ))
echo
echo "##### finished in $MIN min"
grep "SFM_RESULT" "$LOG" | tail -1
echo "SPLAT: $PWD/$SCENE/$NAME.ply"
echo "View it with:  ./view-splat.sh $NAME"
