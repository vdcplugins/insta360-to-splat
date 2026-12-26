# Troubleshooting

Find the symptom, try the first fix listed, and rerun. `./make-splat.sh <name>`
resumes from the first unfinished stage, so after changing something delete
that stage's marker (see SKILL.md, section 3) or use `--redo`.

## Setup

**`brew install colmap` fails or starts compiling for a long time.** Homebrew
only has ready-made COLMAP builds for recent macOS versions. On an older macOS
it builds from source, which is slow and can fail. Use COLMAP's own Mac build
instead: download `colmap-arm64-macos.zip` from
https://github.com/colmap/colmap/releases/latest, unpack it, find the `colmap`
executable inside, and point the scripts at it with
`export COLMAP=/full/path/to/colmap` (or place it so that
`tools/colmap/bin/colmap` exists). Clear the quarantine flag with
`xattr -dr com.apple.quarantine <folder>`.

**"brush_app cannot be opened because the developer cannot be verified".**
The quarantine flag is still set: `xattr -dr com.apple.quarantine tools/brush`.

**Intel Mac.** Brush publishes no Intel Mac build. It can be built from source
with Rust (`cargo build --release` in a clone of
https://github.com/ArthurBrussee/brush), then `export BRUSH=/path/to/brush_app`.
Expect training to be very slow on Intel graphics. Say honestly that this
machine is a poor fit before starting down this road.

**A flag is rejected ("unrecognised option").** COLMAP and Brush rename
options between versions. The scripts ask the installed binary for the GPU and
step-count flag names, but a newer release could move others. Run
`colmap <command> -h` or `tools/brush/brush_app --help`, find the new name,
fix the script, and tell the person what changed.

## Stage 1: frames

**"holds only one lens ... partner file is not next to it".** The recording is
split into `_00_` and `_10_` files and only one was copied. Get both from the
camera card.

**"looks like an ordinary flat video".** The file is not 360 footage (a
single-lens mode, or an edited "reframed" export). Only raw `.insv` files or
full 2:1 360 exports work.

**Images are sideways, upside down, or one lens looks rotated relative to the
other.** The dual-stream layout (one file, two video streams) is the tested
one. The side-by-side (`sbs`) and two-file (`pair`) layouts are handled by the
same code but have not been run on real footage, and some camera models store
one lens rotated. Check with
`ffprobe -v error -show_streams <file> | grep -E "width|height|rotation"`.
If a lens is rotated, add a `transpose` or `hflip,vflip` filter for that lens
in `lens_sources()` in `scripts/extract_sharp.py`, look at the images again,
and tell the person what you changed.

**Black corners in the images.** The lens covers less than assumed. Lower
`--hfov` (try 75) or `--ih-fov` (try 185) on `extract_sharp.py`.

**The camera holder shows up in the splat as a ghost.** They should have been
hidden automatically; check `people.json` exists in the scene folder and look
at `scripts/mask_people.py scenes/<name> --preview`. If the detector missed
them, `--redo --hide-everyone` is the blunt fix (it also hides photos of
people), and `--redo --no-low-views` drops the downward views entirely at the
cost of the floor. Next time, hold the camera higher.

**Very few frames kept, many "blurry blocks skipped".** The footage is shaky or
dark. It can still work; if stage 2 then does badly, the fix is refilming
slower in better light.

## Stage 2: camera positions

**Under about 50% of images placed, or several small parts.** In rough order
of usefulness:

1. Look at where the break is. Image names carry the clip and frame number
   (`v02_f00147_...`); list which frame ranges made it into the best part with
   `colmap model_analyzer` or by reading `recon/images/` after undistorting.
   A break at a doorway, a dark hallway or a fast turn is a filming gap.
2. More frames: rerun with `--best`. Smaller steps between frames help most
   when the breaks are at turns and doorways.
3. If clips do not connect to each other but each works alone, they do not
   overlap enough. Process them as separate scenes, or film a linking walk.
4. For a small job, force the thorough matcher:
   `MATCHER=exhaustive bash scripts/run_sfm.sh scenes/<name>`. Cost grows with
   the square of the image count, so only under about 1,500 images.
5. More features: `FEATURES=16384 bash scripts/run_sfm.sh scenes/<name>`.
   Helps on plain walls and low-texture rooms. Roughly doubles matching time.

**Loop detection fails or cannot download its vocabulary tree.** The script
carries on without it (a warning appears in the log). A walk that
returns to its start may then show doubled walls where the ends meet. With a
network connection the download works on its own; or download a tree by hand
and pass `VOCAB_TREE=/path/to/tree.bin`.

**It has been matching for hours.** That is normal for large jobs: this step
has no graphics-chip acceleration on a Mac. The log shows which block of
images it is on. If the estimate is unacceptable, stop it and rerun with
`--quick`, or split the videos into smaller scenes.

**Do not** switch to COLMAP's global mapper or add a rig constraint to speed
things up or tidy the result. Both were tried on this kind of footage and both
broke the reconstruction into fragments; see `how-it-works.md`.

## Stage 3: training

**Brush exits, the Mac freezes, or memory pressure goes red.** Too many or too
large images for this machine's memory. Lower the load:
`MAX_RES=1000 bash scripts/run_train.sh scenes/<name>`, and if that is not
enough add `BRUSH_ARGS="--max-splats 3000000"`. An 8 GB Mac should use
`--quick` settings throughout.

**Floating blobs and haze around the scene.** Normal for sky, windows, mirrors
and anything that moved. Trim them in https://superspl.at/editor. Fewer appear
on overcast days.

**The splat is sharp in some places and mush in others.** The mushy places
were seen from too few positions. This is a filming issue: walk closer and
around those areas, on a second clip of the same place, and rerun with both
clips.

**Doubled or ghosted walls.** The start and end of a loop did not join up, or
two clips were placed slightly apart. Check that loop detection ran (log), then
try `--best`.

## Disk

Each scene keeps its images twice (`images/` and `recon/images/`), plus the
matching database and a splat every 5,000 steps. After the person is happy
with a result, `recon/`, `database.db` and `output/` can go; keep
`<name>.ply`. Ask before deleting.
