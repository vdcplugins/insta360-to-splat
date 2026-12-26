# Shared by the stage scripts: find the tools, small helpers. Source, don't run.

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

# Homebrew may not be on PATH in a non-login shell.
for b in /opt/homebrew/bin /usr/local/bin; do
  case ":$PATH:" in *":$b:"*) ;; *) [ -d "$b" ] && PATH="$b:$PATH" ;; esac
done
export PATH

find_tool() {   # find_tool <ENV value> <candidate>...  -> prints first that exists
  local override="$1"; shift
  if [ -n "$override" ]; then echo "$override"; return 0; fi
  local c
  for c in "$@"; do
    if [ -x "$c" ]; then echo "$c"; return 0; fi
    if command -v "$c" >/dev/null 2>&1; then command -v "$c"; return 0; fi
  done
  return 1
}

COLMAP="$(find_tool "${COLMAP:-}" "$REPO/tools/colmap/bin/colmap" "$REPO/tools/colmap/bin/colmap.exe" colmap colmap.exe || true)"
BRUSH="$(find_tool "${BRUSH:-}" "$REPO/tools/brush/brush_app" "$REPO/tools/brush/brush_app.exe" brush_app brush brush_app.exe || true)"

need_tool() {   # need_tool <name> <path>
  if [ -z "$2" ]; then
    echo "ERROR: $1 is not installed. Run ./setup.sh from the repo folder first." >&2
    exit 1
  fi
}

# Does this COLMAP command accept this option? Option names moved between
# COLMAP versions, so ask the installed binary instead of assuming.
colmap_has() {  # colmap_has <command> <Option.name>
  "$COLMAP" "$1" -h 2>&1 | grep -q -- "--$2 "
}

run_py() {      # a local tools/venv if there is one, else uv (handles Python
                # and the packages each script lists), else plain python
  local vp
  for vp in "$REPO/tools/venv/bin/python" "$REPO/tools/venv/Scripts/python.exe"; do
    if [ -x "$vp" ]; then "$vp" "$@"; return; fi
  done
  if command -v uv >/dev/null 2>&1; then uv run --quiet --script "$@"
  elif command -v python3 >/dev/null 2>&1 && python3 -c "" 2>/dev/null; then python3 "$@"
  else python "$@"; fi
}

stamp() { echo; echo "=== $1  ($(date '+%H:%M:%S')) ==="; }
