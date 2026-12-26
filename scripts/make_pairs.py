#!/usr/bin/env python3
# /// script
# requires-python = ">=3.9"
# dependencies = []
# ///
"""
Write the list of image pairs COLMAP should try to match.

Every kept video frame was cut into several views pointing in known
directions. Matching every image against every other is thorough but far too
slow on a CPU, and matching only against the next few images in time gives
pairs taken a fraction of a second apart, with too little camera movement
between them to work out depth.

So pairs are chosen on purpose:
  - a frame is paired with frames 1, 2, 3, 4, 6, 8, 12, 16, 24, 32, 48 and 64
    steps away in time (near ones for continuity, far ones for baseline);
  - within such a frame pair, only views that point in similar directions
    are paired, because views facing opposite ways share nothing;
  - views of the same frame that overlap are paired too, which ties the two
    lenses together.

Usage: make_pairs.py <scene_dir>      -> writes <scene_dir>/pairs.txt
Standard library only.
"""
import json
import math
import os
import re
import sys

OFFSETS = [1, 2, 3, 4, 6, 8, 12, 16, 24, 32, 48, 64]
MAX_ANGLE = float(os.environ.get("PAIR_ANGLE", "70"))   # degrees between view centres


def direction(yaw, pitch, lens):
    y, p = math.radians(yaw), math.radians(pitch)
    x, yy, z = math.sin(y) * math.cos(p), math.sin(p), math.cos(y) * math.cos(p)
    if lens == 1:                 # the second lens faces the other way
        x, z = -x, -z
    return (x, yy, z)


def angle(a, b):
    d = max(-1.0, min(1.0, sum(i * j for i, j in zip(a, b))))
    return math.degrees(math.acos(d))


def main():
    scene = sys.argv[1]
    info = json.load(open(os.path.join(scene, "extract.json")))
    dirs = [direction(*s) for s in info["slots"]]
    ns = len(dirs)
    near = [[t for t in range(ns) if angle(dirs[s], dirs[t]) <= MAX_ANGLE]
            for s in range(ns)]

    # images grouped as clip -> frame -> slot -> file name
    pat = re.compile(r"^(v\d+)_f(\d+)_s(\d+)\.jpg$")
    clips = {}
    for name in sorted(os.listdir(os.path.join(scene, "images"))):
        m = pat.match(name)
        if m:
            clips.setdefault(m.group(1), {}).setdefault(int(m.group(2)), {})[int(m.group(3))] = name

    pairs = 0
    with open(os.path.join(scene, "pairs.txt"), "w", newline="\n") as out:
        for clip in sorted(clips):
            frames = sorted(clips[clip])
            for idx, f in enumerate(frames):
                a = clips[clip][f]
                for s in a:                      # same frame, overlapping views
                    for t in near[s]:
                        if t > s and t in a:
                            out.write(f"{a[s]} {a[t]}\n")
                            pairs += 1
                for off in OFFSETS:              # other frames, similar directions
                    if idx + off >= len(frames):
                        break
                    b = clips[clip][frames[idx + off]]
                    for s in a:
                        for t in near[s]:
                            if t in b:
                                out.write(f"{a[s]} {b[t]}\n")
                                pairs += 1
    nimg = sum(len(fr) for c in clips.values() for fr in c.values())
    per = sum(len(n) for n in near) / ns
    print(f"{pairs} pairs for {nimg} images "
          f"({pairs / max(1, nimg):.0f} per image; each view overlaps {per:.1f} of {ns})")


if __name__ == "__main__":
    main()
