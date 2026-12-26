#!/bin/bash
# One-time setup on a Mac: installs ffmpeg, COLMAP and uv with Homebrew, and
# downloads the Brush splat trainer into tools/. Safe to run again; it only
# installs what is missing. Run with --check to report without installing.
set -e
cd "$(dirname "$0")"
CHECK=0; [ "$1" = "--check" ] && CHECK=1
BRUSH_VERSION="v0.3.0"
BRUSH_URL="https://github.com/ArthurBrussee/brush/releases/download/$BRUSH_VERSION/brush-app-aarch64-apple-darwin.tar.xz"

for b in /opt/homebrew/bin /usr/local/bin; do [ -d "$b" ] && PATH="$b:$PATH"; done
export PATH
ok()   { echo "  ok       $1"; }
miss() { echo "  MISSING  $1"; MISSING=1; }
MISSING=0

if [ "$(uname -s)" != "Darwin" ]; then
  echo "This setup script is for macOS. On another system install ffmpeg, COLMAP,"
  echo "uv and Brush yourself; the other scripts find them on PATH or through the"
  echo "COLMAP and BRUSH environment variables."
  exit 1
fi
if [ "$(uname -m)" != "arm64" ]; then
  echo "This Mac has an Intel processor. Brush only publishes a ready-made Mac"
  echo "build for Apple Silicon (M1 or newer), so setup cannot finish here."
  echo "Brush can be built from source instead: https://github.com/ArthurBrussee/brush"
  exit 1
fi

echo "Checking tools..."
if ! command -v brew >/dev/null 2>&1; then
  miss "Homebrew"
  echo
  echo "Homebrew is needed first. It asks for the Mac's password, so it has to be"
  echo "run by hand: open the Terminal app, paste this line, and follow the prompts:"
  echo
  echo '  /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"'
  echo
  echo "Then run ./setup.sh again."
  exit 1
fi
ok "Homebrew"

for pkg in ffmpeg colmap uv; do
  if command -v "$pkg" >/dev/null 2>&1; then
    ok "$pkg"
  elif [ "$CHECK" = 1 ]; then
    miss "$pkg"
  else
    echo "  installing $pkg (this can take a few minutes)..."
    brew install "$pkg"
    ok "$pkg"
  fi
done

if [ -x tools/brush/brush_app ]; then
  ok "Brush ($BRUSH_VERSION)"
elif [ "$CHECK" = 1 ]; then
  miss "Brush"
else
  echo "  downloading Brush $BRUSH_VERSION..."
  mkdir -p tools/brush
  curl -fL --progress-bar -o tools/brush.tar.xz "$BRUSH_URL"
  tar -xJf tools/brush.tar.xz -C tools/brush --strip-components 1
  rm -f tools/brush.tar.xz
  chmod +x tools/brush/brush_app
  # Downloaded apps are quarantined by macOS; clear that so it can run.
  xattr -dr com.apple.quarantine tools/brush 2>/dev/null || true
  ok "Brush ($BRUSH_VERSION)"
fi

chmod +x make-splat.sh view-splat.sh setup.sh 2>/dev/null || true
mkdir -p inbox scenes

echo
if [ "$MISSING" = 1 ]; then
  echo "Some tools are missing. Run ./setup.sh (without --check) to install them."
  exit 1
fi
if ! ffmpeg -hide_banner -filters 2>/dev/null | grep -q v360; then
  echo "WARNING: this ffmpeg has no v360 filter. Run: brew reinstall ffmpeg"
  exit 1
fi
echo "Everything is installed."
echo "Disk free here: $(df -h . | awk 'NR==2 {print $4}')  (a house-sized scene needs roughly 10-20 GB)"
echo "Next: put the .insv videos in the inbox folder and run ./make-splat.sh <name>"
