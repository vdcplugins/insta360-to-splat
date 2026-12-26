---
name: make-splat
description: >-
  Turn Insta360 360-degree video (.insv files, or a 360 .mp4 export) into a 3D
  Gaussian splat on this Mac, end to end: check the tools, extract sharp
  frames, solve camera positions with COLMAP, train with Brush, judge the
  result and open it in a viewer. Use whenever the person wants to make,
  process, redo, improve or view a splat or "3D scan", mentions the videos,
  the camera, the SD card or the inbox folder, drags video files into the
  chat, asks how long processing will take, or reports that a splat looks
  wrong (holes, blur, floating blobs, missing rooms, themselves in the scene).
---

# Make a Gaussian splat from Insta360 video

The person has 360° video of a real place and wants a 3D scene of it. One
command does the work; your job is to get the inputs right, keep them informed
during a long run, judge the result honestly, and fix it if it is poor.

```
./make-splat.sh <name>   →   scenes/<name>/<name>.ply
```

Run everything from the repo root.

## 1. Check the tools (every session, takes a second)

```bash
./setup.sh --check
```

If anything is missing, run `./setup.sh`. It installs ffmpeg, COLMAP and uv
with Homebrew and downloads Brush into `tools/`. Two things it cannot do
itself:

- **Homebrew is missing.** Installing it asks for the Mac's password, which
  needs a real terminal. Give the person the one line `setup.sh` prints and
  ask them to paste it into the Terminal app, then run `./setup.sh` again.
- **Intel Mac.** Brush has no ready-made Intel build. Say so plainly and stop;
  see `references/troubleshooting.md` for the build-from-source route if they
  want it.

## 2. Find the videos

Look in `inbox/` first. If it is empty, the person may have dragged files into
the chat (that pastes their paths, use them where they are) or the camera card
may still be plugged in: look for `/Volumes/*/DCIM/Camera01/VID_*.insv`. Offer
to copy from the card into `inbox/` rather than processing off the card.

Which files count:

- `VID_*.insv` are the recordings. `LRV_*` files are low-resolution previews;
  the scripts skip them.
- A recording stored as two files, `..._00_...` and `..._10_...`, is one lens
  each. Both must be present; pass only the `_00_` one.
- A `.mp4` or `.mov` that is exactly twice as wide as tall is a stitched 360
  export and also works.

Then settle two things, asking only if you cannot tell:

- **A short name for the place** (`farmhouse`, `barn`). It becomes the folder
  and file name. Lower case, no spaces.
- **Whether every clip shows the same place.** Clips are combined into one
  splat, which only works if they overlap. Recording times in the file names
  (`VID_YYYYMMDD_HHMMSS`) are a good hint: clips minutes apart are usually one
  visit. If the inbox mixes places, run each place separately by listing its
  files: `./make-splat.sh barn inbox/VID_a.insv inbox/VID_b.insv`.

## 3. Say what to expect, then run it

Before starting, tell the person roughly how long it will take and that the
Mac should stay awake and plugged in. See "How long it takes" below. Check
free disk with `df -h .`; a full run of a house wants 10-20 GB.

Start the run in the background so the conversation stays usable, and keep
the Mac awake for its duration:

```bash
caffeinate -i ./make-splat.sh farmhouse
```

Progress goes to `scenes/<name>/log.txt`. The three stages are marked
`[1/3]`, `[2/3]`, `[3/3]`. Check in when a stage finishes rather than
polling constantly, and tell the person in one line where things stand.

For a first try on new footage, or when the person is impatient, use
`--quick`: a rough but real splat in a fraction of the time, good for
finding out whether the footage works before spending hours on it.

| option | frames kept | image size | training | use for |
|---|---|---|---|---|
| `--quick` | up to 80 | 1000 px | 7,000 steps | checking footage |
| (default) | up to 200 | 1200 px | 30,000 steps | the normal result |
| `--best` | up to 400 | 1400 px | 30,000 steps | a keeper, left overnight |

The same command resumes after an interruption: finished stages are skipped.
`--redo` wipes the scene and starts over. To redo from one stage on, delete
that stage's marker and rerun: `extract.json` (stage 1), `sparse/best.txt`
(stage 2), `<name>.ply` (stage 3).

## 4. Look at the frames after stage 1

When `[1/3]` finishes, open three or four images from
`scenes/<name>/images/` with the Read tool and check:

- **Upright and sensible.** Walls vertical, ground at the bottom. Sideways or
  upside-down pictures mean the camera was not held upright, or the file is a
  layout the scripts guessed wrong; see troubleshooting.
- **The person holding the camera** is found and hidden automatically after
  frames are picked (`people.json` and `masks/` appear in the scene folder).
  To see what was hidden, run
  `scripts/mask_people.py scenes/<name> --preview` and open a few pictures in
  `masks_preview/`: magenta is hidden, cyan is a person-shaped thing that was
  kept (framed photos, portraits). If the holder is not magenta, or a family
  photo is, say so before the long stages run. `--hide-everyone` hides every
  person; `--show-me` hides no one.
- **Sharpness and exposure.** Mostly crisp, not black, not blown out.

It is worth stopping a bad run here. Stage 2 is the expensive one.

## 5. Judge the result

Stage 2 ends with a line like:

```
SFM_RESULT registered=1873 total=2240 percent=83 best=sparse/0/
```

That is how many of the pictures COLMAP managed to place in one connected
model. Everything outside it is missing from the splat.

| percent placed | meaning | what to do |
|---|---|---|
| 80 or more | good | carry on, nothing to fix |
| 50 to 80 | usable, parts of the walk are missing | let it finish, show the result, offer a rerun with `--best` |
| under 50 | the walk broke into pieces | training will only show a fragment; see troubleshooting before spending the time |

Reprojection error near 1 px is normal; much above 1.5 px suggests trouble.

When the run finishes, tell the person plainly: how much of the footage made
it in, how long it took, and where the file is. Then open it:

```bash
./view-splat.sh farmhouse
```

That opens a Brush window with the splat. The `.ply` also opens in any splat
viewer; dragging it onto https://superspl.at/editor in a browser is the
easiest way to show it on another machine or trim stray blobs.

If the splat is disappointing, read `references/troubleshooting.md`. Most
problems trace back to how the video was filmed, and the honest answer is
often "film that part again, slower"; the filming tips are in `README.md`.
Say that kindly and specifically (which part, what to change) rather than
tuning settings forever.

## How long it takes

Stage 2 dominates, and it runs on the processor, not the graphics chip. Rough
guide for an Apple Silicon Mac; newer and Pro/Max chips are faster:

| setting | pictures | expect (estimate) |
|---|---|---|
| `--quick` | about 1,300 | 1 to 2 hours |
| (default) | about 3,200 | 4 to 8 hours: run it overnight |
| `--best` | about 6,400 | most of a day; use the faster Mac |

These are estimates, not measurements on a Mac. The one measured data point is
a 24-thread desktop PC on the CPU: 672 pictures took 1 minute to find features
and 22 minutes to match. A laptop chip will be a few times slower per picture.
After the first run on this Mac, read the stage times from `log.txt` and give
the person real numbers from then on.

A very short clip (under about 20 seconds) is sampled more densely so at least
40 frames are kept, about 650 pictures at any setting.

Time grows with the number of frames kept, not the length of the video: the
frame cap (80 / 200 / 400) is what bounds it. A ten-minute video and a
three-minute video cost about the same at the same setting; the longer one is
just sampled more thinly, which past a point hurts quality. For a large
property, several separate scenes (outside, ground floor, upstairs) beat one
enormous one.

## Rules

- Never delete or move anything in `inbox/`. Those are the originals.
- Do not hand-edit the scripts to get past an error on the person's machine
  without telling them; if a tool version changed a flag, fix it and say so.
- Do not claim a splat is good without the `SFM_RESULT` number to back it.
- Scenes are big. Before deleting an old scene to free space, ask.

## Reference files

- `references/troubleshooting.md`: symptoms and fixes for setup failures,
  poor reconstructions, memory and disk problems, unusual file layouts.
- `references/how-it-works.md`: why the pipeline is built this way, every
  tuning knob, and what has and has not been tested.
