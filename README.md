# Insta360 to Gaussian splat

Turns 360° video from an Insta360 camera into a 3D Gaussian splat: a
photo-real 3D scene of a place that you can fly around in. Made for a Mac with
Apple Silicon (M1 or newer), driven by Claude Code.

## The short version

First time only, get the folder onto the Mac. In the Terminal app:

```bash
cd ~/Documents
git clone https://github.com/vdcplugins/insta360-to-splat.git
cd insta360-to-splat
claude
```

(Or open Claude Code anywhere and say: "clone
https://github.com/vdcplugins/insta360-to-splat into my Documents folder and
set it up".)

Then, every time:

1. Open the `insta360-to-splat` folder in Claude Code.
2. Drag the `.insv` video files from the camera into the `inbox` folder.
3. Tell Claude: **"make a splat of the house"**.

Claude checks that the tools are installed (and installs them the first time),
runs the three processing steps, tells you how it went, and opens the result in
a viewer. A few minutes of video takes a few hours to process. It is fine to
leave it running overnight.

## Filming tips

These make more difference than any setting.

- **Hold the camera above your head on the stick, stick straight up.** You are
  found and hidden automatically, but the less of you in the picture, the more
  of the room there is to use.
- **Use the camera's highest video setting** (8K or 5.7K, not 4K). It is the
  single biggest improvement to sharpness.
- **Stop recording before you lower the camera.** The last second, with a hand
  reaching for the button, is the hardest part to clean up.
- **Walk slowly and smoothly.** About half normal walking pace. Blurry frames
  are thrown away, so rushing leaves gaps.
- **Do not stand still and spin.** The software works out depth from the camera
  *moving* through space. Keep walking.
- **Close your loops.** Walk around the outside of the house and finish where
  you started. Indoors, go into each room and come back out the same door.
- **Go around twice at different distances** for the outside: once close to
  the walls, once further back.
- **Even light.** Overcast days are ideal outdoors. Indoors, turn the lights
  on and open the curtains.
- **Keep people, pets and cars from moving through the shot** where you can.
- **One place per batch.** Several clips of the same house can be combined
  into one splat. Clips of different places need separate runs.
- Record in the normal 360 video mode. Copy the `VID_....insv` files from the
  camera's card (in `DCIM/Camera01`). Ignore the `LRV_` files. If a recording
  has two files that differ only by `_00_` and `_10_`, copy both.

## Running it by hand

Claude runs these for you, but they are ordinary commands:

```bash
./setup.sh                      # one time: installs ffmpeg, COLMAP, uv, Brush
./make-splat.sh farmhouse       # uses every video in inbox/
./view-splat.sh farmhouse       # opens the finished splat
```

`make-splat.sh` options: `--quick` for a fast rough preview, `--best` for more
detail (much slower), `--redo` to start a scene over. Running the same command
again picks up where it stopped.

The result is `scenes/<name>/<name>.ply`. That file also opens in any splat
viewer, for example by dragging it onto <https://superspl.at/editor>.

## How it works

```
.insv video ──► sharp still images ──► camera positions ──► splat (.ply)
               extract_sharp.py        COLMAP                Brush
```

1. **Sharp frames.** Every frame is scored for sharpness and only the sharpest
   one in each fraction of a second is kept. Each kept frame is cut into 16
   ordinary flat pictures, 8 from each lens. The two lenses are never blended,
   so there is no stitching seam, and nothing points at the person holding the
   camera.
2. **Camera positions.** COLMAP finds matching points between pictures and
   solves where the camera was for each one. This is the slow step.
3. **Training.** Brush builds the splat from the pictures and positions, using
   the Mac's graphics chip.

Details and tuning notes are in `.claude/skills/make-splat/`.
