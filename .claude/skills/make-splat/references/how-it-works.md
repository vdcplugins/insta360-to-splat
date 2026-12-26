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

**The operator is removed by geometry.** No view is aimed down. The lowest
views are centred 18° below the horizon, so with the camera held above the
head the person holding it is outside every picture. No masking step.

**Views per lens** (8, so 16 pictures per kept frame): centre, left, right,
straight up, two upper diagonals, two lower corners. `--no-low-views` drops
the lower two.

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
- CPU feature extraction and matching. COLMAP's GPU path needs CUDA, which a
  Mac does not have.
- **Matching uses a chosen pair list** (`scripts/make_pairs.py`). Each frame
  is paired with frames 1, 2, 3, 4, 6, 8, 12, 16, 24, 32, 48 and 64 steps
  away in time, and only between views that point within 70° of each other.
  Near frames give continuity; far frames give the camera movement needed to
  work out depth. Matching only immediate neighbours was tried first and
  placed just 50% of a test clip, in ten fragments. Matching everything
  against everything is the most thorough but far too slow on a CPU
  (`MATCHER=exhaustive` forces it for small jobs).
- **Loop detection** runs as a second pass on scenes over 70 frames or with
  several clips, so revisited places join up and clips connect. COLMAP
  downloads the vocabulary tree it needs on first use.
- **Incremental mapper with relaxed thresholds** (`init_min_tri_angle 4`,
  `tri_min_angle 0.75`, `abs_pose_min_num_inliers 15`, `min_num_matches 10`).
  Views cut from the same frame share one position, so many image pairs have
  no baseline at all; the default thresholds reject too much.
- The largest connected model is recorded in `sparse/best.txt` and used for
  training.

### Things that were tried and made it worse

- **Global mapper (GLOMAP).** On an indoor walk it placed 39 of 360 images
  where the incremental mapper placed most of them from the same matches.
- **Rig constraint** (telling COLMAP the 16 views of a frame are rigidly
  attached). Produced solver errors and split the scene into about four small
  parts; the unconstrained mapper connected roughly twice as many images at
  the same accuracy.
- **Stitching first** (cubemap or panorama tiles). Works, but bakes in the
  seam.

## Stage 3: `scripts/run_train.sh` (Brush)

Copies the best model into a training folder (`recon/`) and trains with
Brush, which uses the Mac's graphics chip through Metal. A `.ply` is written
every 5,000 steps into `output/`, and the last one is copied to
`<name>.ply`. `MAX_RES` and `BRUSH_ARGS` pass limits through; see
`tools/brush/brush_app --help`.

## What has been tested

Be straight with the person about this when something misbehaves.

- **Tested:** frame extraction on a real dual-stream `.insv` (one file, two
  2880x2880 video streams); COLMAP 4.2.1 CPU feature extraction, sequential
  matching with loop detection, and its automatic vocabulary-tree download.
  The pipeline design (per-lens views, relaxed incremental mapper, Brush
  training) produced a good splat of an indoor walk-through with GPU COLMAP.
- **Not tested:** anything on an actual Mac, including `setup.sh`; the `pair`,
  `sbs` and `equirect` input layouts; outdoor scenes; runs larger than about
  700 pictures on the CPU; multiple clips combined into one scene.

