#!/bin/bash
# Open a finished splat in the Brush viewer.
#   ./view-splat.sh <scene-name>      (or a path to any .ply)
# Mouse: drag to orbit, scroll to zoom, right-drag or WASD to move.
cd "$(dirname "$0")"
. scripts/common.sh
need_tool Brush "$BRUSH"
TARGET="${1:?usage: view-splat.sh <scene-name>}"
[ -f "$TARGET" ] || TARGET="scenes/$1/$1.ply"
[ -f "$TARGET" ] || { echo "ERROR: no splat found for '$1'. Finished splats:" >&2; ls scenes/*/*.ply 2>/dev/null >&2; exit 1; }
exec "$BRUSH" "$TARGET" --with-viewer
