#!/usr/bin/env python3
# /// script
# requires-python = ">=3.9"
# dependencies = ["ultralytics", "numpy", "pillow"]
# ///
"""
Mask out the person holding the camera (the "pilot"), and only them.

A person detector alone is too blunt: it would also blank out framed family
photos, portraits and posters, which belong in the scene. What sets the pilot
apart is that they move WITH the camera. Each picture is one of a fixed set of
view directions, so across the whole video the pilot stays in the same part
of each view, while everything in the room slides past.

  1. detect  - outline every person-shaped thing in every image.
  2. track   - for each view direction, count how often each pixel is
               "person" over all frames. The pilot is the region that is
               person most of the time.
  3. select  - keep only the detections that fall in that region. Photos and
               passers-by are left alone.
  4. fill    - where the region is person in most frames, mask it even on a
               frame where the detector missed.

Masks go to <scene>/masks/<image>.png, black = ignore. COLMAP skips those
pixels when finding features and Brush skips them when training. Existing
masks (from --exclude-cone) are combined with these.

Usage: mask_people.py <scene_dir> [--everyone] [--preview]
"""
import argparse
import json
import os
import re
import sys

import numpy as np
from PIL import Image, ImageFilter

WORK = 350          # masks are tracked at this size, then scaled back up


def grow(mask, px):
    """Widen a boolean mask by px pixels."""
    if px < 1 or not mask.any():
        return mask
    im = Image.fromarray((mask * 255).astype(np.uint8)).filter(ImageFilter.MaxFilter(2 * px + 1))
    return np.asarray(im) > 0


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("scene")
    ap.add_argument("--model", default="yolo11s-seg.pt",
                    help="segmentation model; downloaded on first use")
    ap.add_argument("--conf", type=float, default=0.15,
                    help="detection confidence; lower finds more")
    ap.add_argument("--often", type=float, default=0.35,
                    help="a pixel belongs to the pilot region if it is person in "
                         "at least this share of frames")
    ap.add_argument("--always", type=float, default=0.65,
                    help="above this share the pixel is masked in every frame, "
                         "detected or not")
    ap.add_argument("--grow", type=float, default=3.0,
                    help="widen the final outline by this percent of the image size")
    ap.add_argument("--everyone", action="store_true",
                    help="mask every detected person, not just the pilot "
                         "(this also hides photos and portraits of people)")
    ap.add_argument("--preview", action="store_true",
                    help="also write masks_preview/: magenta = masked, "
                         "cyan = detected but kept")
    args = ap.parse_args()

    from ultralytics import YOLO

    images_dir = os.path.join(args.scene, "images")
    masks_dir = os.path.join(args.scene, "masks")
    prev_dir = os.path.join(args.scene, "masks_preview")
    pat = re.compile(r"_s(\d+)\.jpg$", re.I)
    names = sorted(n for n in os.listdir(images_dir) if pat.search(n))
    if not names:
        sys.exit(f"no images in {images_dir}")
    os.makedirs(masks_dir, exist_ok=True)
    if args.preview:
        os.makedirs(prev_dir, exist_ok=True)

    cache = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools", "models")
    os.makedirs(cache, exist_ok=True)
    model = YOLO(os.path.join(cache, args.model))

    # ---- 1. detect -------------------------------------------------------
    inst = {}                       # image name -> list of WORK x WORK bool masks
    batch = 16
    for i in range(0, len(names), batch):
        chunk = names[i:i + batch]
        results = model.predict([os.path.join(images_dir, n) for n in chunk],
                                classes=[0], conf=args.conf, verbose=False)
        for name, res in zip(chunk, results):
            found = []
            if res.masks is not None:
                for m in res.masks.data.cpu().numpy():
                    small = Image.fromarray((m > 0.5).astype(np.uint8) * 255).resize((WORK, WORK))
                    found.append(np.asarray(small) > 127)
            inst[name] = found
        print(f"    ... {min(i + batch, len(names))}/{len(names)} images checked", flush=True)

    # ---- 2. track: how often is each pixel of each view "person"? ---------
    slot_of = {n: int(pat.search(n).group(1)) for n in names}
    slots = sorted(set(slot_of.values()))
    count = {s: np.zeros((WORK, WORK), np.float32) for s in slots}
    frames = {s: 0 for s in slots}
    for n in names:
        s = slot_of[n]
        frames[s] += 1
        if inst[n]:
            count[s] += np.any(inst[n], axis=0)
    freq = {s: count[s] / max(1, frames[s]) for s in slots}
    region = {s: grow(freq[s] >= args.often, 6) for s in slots}     # pilot may be here
    core = {s: freq[s] >= args.always for s in slots}               # pilot is here

    # ---- 3 + 4. select the pilot's detections, fill the gaps --------------
    n_pilot = n_other = 0
    masked_px = total_px = 0
    for n in names:
        s = slot_of[n]
        pilot = core[s].copy() if not args.everyone else np.zeros((WORK, WORK), bool)
        other = np.zeros((WORK, WORK), bool)
        for m in inst[n]:
            area = max(1, int(m.sum()))
            inside = int((m & region[s]).sum()) / area
            if args.everyone or inside >= 0.4:
                pilot |= m
                n_pilot += 1
            else:
                other |= m
                n_other += 1
        pilot = grow(pilot, int(round(args.grow / 100.0 * WORK)))

        with Image.open(os.path.join(images_dir, n)) as im:
            w, h = im.size
            rgb = np.asarray(im.convert("RGB")) if args.preview else None
        big = np.asarray(Image.fromarray((pilot * 255).astype(np.uint8)).resize((w, h))) > 127
        keep = np.where(big, 0, 255).astype(np.uint8)
        path = os.path.join(masks_dir, n + ".png")
        if os.path.exists(path):                       # combine with the cone
            old = np.asarray(Image.open(path).convert("L"))
            if old.shape == keep.shape:
                keep = np.minimum(keep, old)
        Image.fromarray(keep).save(path)
        masked_px += int((keep == 0).sum())
        total_px += keep.size

        if args.preview:
            out = rgb.copy()
            sel = keep == 0
            out[sel] = (0.35 * out[sel] + 0.65 * np.array([255, 0, 255])).astype(np.uint8)
            ob = np.asarray(Image.fromarray((other * 255).astype(np.uint8)).resize((w, h))) > 127
            ob &= ~sel
            out[ob] = (0.5 * out[ob] + 0.5 * np.array([0, 255, 255])).astype(np.uint8)
            Image.fromarray(out).resize((w // 2, h // 2)).save(
                os.path.join(prev_dir, n), quality=80)

    summary = {"pilot_detections": n_pilot, "other_detections_kept_visible": n_other,
               "masked_percent": round(100.0 * masked_px / max(1, total_px), 1)}
    with open(os.path.join(args.scene, "people.json"), "w") as f:
        json.dump(summary, f, indent=1)
    print(f"[people] pilot masked in {n_pilot} detections; {n_other} other person-shaped "
          f"things left visible; {summary['masked_percent']}% of all pixels masked")


if __name__ == "__main__":
    main()
