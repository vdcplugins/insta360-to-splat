# How it works, and why

Three stages. The first is where the quality comes from; the other two are
standard tools with settings chosen for this kind of footage.

## Stage 1: `scripts/extract_sharp.py`

**Blur-aware frame selection.** Walking with a camera on a stick smears fine
detail in most frames. Sampling at a fixed rate picks blurry frames as often
as sharp ones. Instead every frame gets a sharpness score (variance of the
Laplacian on a 480 px grayscale copy) and only the sharpest frame in each
block is kept. Blocks that are blurry throughout are skipped. This is the
single biggest quality lever.

**No stitching.** An Insta360 has two back-to-back fisheye lenses. Stitching
them into one panorama blends the two images along a seam, and that blend
shows up in a reconstruction as a jagged line, worst overhead. Here each lens
is treated as its own camera: flat perspective views are cut from one lens at
a time (`v360=fisheye:flat`), so no picture ever contains the seam. The views
near each lens's rim overlap the other lens's views, which is how the two
halves get tied together.

**The person holding the camera is masked, not cropped out.** Hand-held
indoors, the holder shows up in the lower views, and dropping those views
loses the floor. `scripts/mask_people.py` outlines every person-shaped thing,
then keeps only the one that stays in the same part of each view direction
across the whole video (the holder moves with the camera; framed photos and
portraits do not). Masks land in `masks/`, black = ignore, and both COLMAP
and Brush skip those pixels. `--show-me` turns it off, `--hide-everyone`
masks every person.

**Views per lens** (8, so 16 pictures per kept frame). Default, for a camera
hand-held indoors: centre, left, right, two upper diagonals, one view angled
45° down and two lower corners. `--overhead` (camera on a pole) swaps the
down view for one straight up and raises the lower corners.

Stitched 2:1 exports (`equirect`) get 12 views cut from the panorama instead:
six around the horizon and six angled up. These carry the stitch seam, so raw
`.insv` is preferred when available.

### Knobs

| flag | default | effect |
|---|---|---|
| `--rate` | 2 | frames kept per second of video |
| `--max-frames` | 200 | cap on kept frames across all clips; the rate drops to fit |
| `--size` | 1200 | pixels per view; more gives more matchable detail and costs time |
| `--hfov` | 85 | field of view of each view |
| `--min-frames` | 40 | short clips: the rate rises until this many frames are kept |
| `--min-frac` | 0.35 | a block is skipped if its best frame is below this fraction of median sharpness |
| `--start`, `--dur` | whole clip | process only part of each clip |
| `--no-low-views` | off | 6 views per lens instead of 8 |
| `--ih-fov` | 193 | the fisheye lens's own field of view |
| `--layout` | auto | force `dual`, `pair`, `sbs` or `equirect` |
| `--score-only` | off | print sharpness and frame counts, write nothing |

`make-splat.sh` sets rate, max-frames and size from `--quick` / default /
`--best`. Call `extract_sharp.py` directly for anything else, then run
`make-splat.sh` to continue (it skips stage 1 when `extract.json` exists).

## Stage 2: `scripts/run_sfm.sh` (COLMAP)

- One shared `PINHOLE` camera: every picture is the same synthetic view, so
  there is no lens distortion to solve for.
- The camera is known exactly (focal length from view size and field of
  view), so it is given to COLMAP and held fixed.
- **With an NVIDIA card** (a CUDA build of COLMAP): every picture is matched
  against every other. On a 24-second indoor clip (752 pictures, RTX 4060)
  this placed 99% of pictures.
- **On the CPU** (any Mac), when the video carries gyroscope data and the
  camera is in `scripts/lenses.json`: `scripts/gyro_pairs.py` reads how the
  camera turned (`scripts/insv_imu.py`), works out which way every view
  faced, and only compares views that could show the same thing: nearby
  moments facing within 60 degrees, plus the 8 most alike-looking views from
  the rest of the walk facing within 50 degrees. About 15 comparisons per
  picture instead of hundreds, and no vocabulary tree, which crashes with
  the faiss that Homebrew currently installs.
- **On the CPU without gyroscope data** (other cameras, stitched exports):
  each picture is matched against the next two frames' views, then against
  the 40 pictures that look most similar anywhere in the scene (COLMAP's
  vocabulary tree; this is the step that crashes with recent faiss, in
  which case the run continues on time-order matches only). On a hard test
  clip this placed 62% in 50 minutes on a desktop. A chosen pair list by
  frame distance alone, with no gyroscope, placed 11% and was removed.
- **Incremental mapper with relaxed thresholds** (`init_min_tri_angle 4`,
  `tri_min_angle 0.75`, `abs_pose_min_num_inliers 15`, `min_num_matches 10`).
  Views cut from the same frame share one position, so many image pairs have
  no baseline at all; the default thresholds reject too much.
- The largest connected model is recorded in `sparse/best.txt` and used for
  training.

### Things that were tried and made it worse

- **Global mapper (GLOMAP).** On an indoor walk it placed 39 of 360 images
  where the incremental mapper placed most of them from the same matches.
- **Rig constraint with the ideal fisheye model.** It only works once the
  lens shape is right; see "Known limits" below.
- **Stitching first** (cubemap or panorama tiles). Works, but bakes in the
  seam.

## Stage 3: `scripts/run_train.sh` (Brush)

Copies the best model into a training folder (`recon/`) and trains with
Brush, which uses the Mac's graphics chip through Metal. A `.ply` is written
every 5,000 steps into `output/`, and the last one is copied to
`<name>.ply`. `MAX_RES` and `BRUSH_ARGS` pass limits through; see
`tools/brush/brush_app --help`.

## Known limits, and what is coming

- **Lens shape and rig lock.** For cameras listed in `scripts/lenses.json`
  (so far: Insta360 X6, measured from one clip of one camera), views are cut
  with the measured lens shape and the 16 views of each moment are solved as
  one rigid unit (`scripts/rig.py`). Done by hand on a test clip this cut the
  error from 2.3 px to 0.6 px, removed ghosting, placed every picture, and
  shortened the camera solve from 48 minutes to 7. The lens spacing in that
  file is set so scenes come out close to real metres (checked against one
  wall-to-wall dimension). **The wired-in version has not been run end to
  end yet**, and not at all on the CPU matching path. If it misbehaves,
  `RIG=0 ./make-splat.sh --redo ...` turns the lock off, and
  `extract_sharp.py --ideal-lens` goes back to the old cut. Other cameras use
  an ideal fisheye and no lock, as before.
- **Real size.** `scripts/scale_splat.py in.ply out.ply --model <length in
  the splat> --real <true length>` resizes a finished splat from one known
  measurement.
- **Resolution.** A clip shot in 4K gives each view only about 850 px of real
  detail. Shoot in the camera's highest mode.

## What has been tested

Be straight with the person about this when something misbehaves.

- **Tested (Windows, NVIDIA card):** frame extraction on real dual-stream
  `.insv` files; person masking; GPU matching and the camera solve; Brush
  training with masks. Each stage was run by itself; `make-splat.sh` as one
  command has only been syntax-checked since masking was added.
- **Tested (CPU matching):** the time-order plus similar-image matcher, on one
  hard clip, on a desktop.
- **Not tested:** anything on an actual Mac, including `setup.sh`; the `pair`,
  `sbs` and `equirect` input layouts; outdoor scenes; multiple clips combined
  into one scene.
