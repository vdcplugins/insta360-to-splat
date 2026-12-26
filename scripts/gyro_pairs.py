#!/usr/bin/env python3
# /// script
# requires-python = ">=3.9"
# dependencies = ["numpy", "opencv-python-headless"]
# ///
"""
Choose which pictures are worth comparing, using the camera's gyroscope.

Comparing every picture with every other is thorough but far too slow
without an NVIDIA card. The camera records how it turned, so the direction
every view was facing is known before any matching is done. Two views facing
well apart cannot show the same thing, so those comparisons are skipped.

For each picture this keeps:
  - views from the next few moments that face within --near-angle of it
  - the --similar most alike-looking views from the rest of the walk that
    face within --far-angle of it (this is what joins up places the walk
    comes back to)
  - between different clips, where directions are not comparable, the most
    alike-looking views

On a solved test clip about 7 in 10 pairs chosen this way turned out to
match, against 1 in 10 when comparing everything.

Usage: gyro_pairs.py <scene> [--rig] -> writes <scene>/pairs.txt
Exits 3 if the videos carry no usable gyroscope data.
"""
import argparse
import json
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import insv_imu  # noqa: E402
from rig import view_rotation  # noqa: E402


def expm(r):
    a = np.linalg.norm(r)
    if a < 1e-12:
        return np.eye(3)
    k = r / a
    K = np.array([[0, -k[2], k[1]], [k[2], 0, -k[0]], [-k[1], k[0], 0]])
    return np.eye(3) + np.sin(a) * K + (1 - np.cos(a)) * K @ K


def orientations(imu, times, A):
    """Camera orientation at each time, starting from identity."""
    t, w = imu["t"], imu["gyro"]
    dt = np.diff(t, append=t[-1])
    out, R, i = [], np.eye(3), int(np.searchsorted(t, times[0]))
    for tm in times:
        j = int(np.searchsorted(t, tm))
        step = np.eye(3)
        for k in range(i, j):
            step = step @ expm(w[k] * dt[k])
        R = A @ step.T @ A.T @ R
        out.append(R)
        i = j
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("scene")
    ap.add_argument("--rig", action="store_true", help="write names as sNN/<frame>.jpg")
    ap.add_argument("--inbox", default=os.path.join(HERE, "..", "inbox"))
    ap.add_argument("--near", type=int, default=2, help="moments either side matched densely")
    ap.add_argument("--near-angle", type=float, default=60.0)
    ap.add_argument("--far-angle", type=float, default=50.0)
    ap.add_argument("--similar", type=int, default=8)
    a = ap.parse_args()
    import cv2

    ex = json.load(open(os.path.join(a.scene, "extract.json")))
    cam = ex.get("lens_model")
    lenses = json.load(open(os.path.join(HERE, "lenses.json")))
    if not cam or "imu_to_lens0" not in lenses.get(cam, {}):
        print("pairs: no gyroscope calibration for this camera")
        return 3
    A = np.array(lenses[cam]["imu_to_lens0"])
    U, _, Vt = np.linalg.svd(A)
    A = U @ Vt
    R1 = np.array(lenses[cam]["lens1_from_lens0"]["rotation"])
    slots = ex["slots"]
    nv = len(slots)
    view = [view_rotation(y, p) @ (R1 if li else np.eye(3)) for (y, p, li) in slots]

    names, flat, D, clip, frame = [], [], [], [], []
    for ci, c in enumerate(ex["clips"]):
        path = os.path.join(a.inbox, c["video"])
        imu = insv_imu.read(path) if os.path.exists(path) else None
        if imu is None or imu["frame_t"] is None:
            print(f"pairs: no gyroscope data found for {c['video']}")
            return 3
        first = int(round(c.get("start", 0.0) * c["fps"]))
        idx = [min(first + k, len(imu["frame_t"]) - 1) for k in sorted(c["keep"])]
        Rs = orientations(imu, imu["frame_t"][idx], A)
        prefix = c.get("prefix", f"v{ci + 1:02d}")
        for fi, R in enumerate(Rs):
            for s in range(nv):
                stem = f"{prefix}_f{fi + 1:05d}"
                flat.append(f"{stem}_s{s:02d}.jpg")
                names.append(f"s{s:02d}/{stem}.jpg" if a.rig else flat[-1])
                D.append(R.T @ view[s].T @ np.array([0.0, 0.0, 1.0]))
                clip.append(ci)
                frame.append(fi)
    have = [os.path.exists(os.path.join(a.scene, "images", f)) for f in flat]
    D, clip, frame = np.array(D), np.array(clip), np.array(frame)

    # How alike two pictures look: tiny grey copies, compared.
    th = np.zeros((len(flat), 24 * 24), np.float32)
    for i, f in enumerate(flat):
        if have[i]:
            im = cv2.imread(os.path.join(a.scene, "images", f), cv2.IMREAD_GRAYSCALE)
            t = cv2.resize(im, (24, 24), interpolation=cv2.INTER_AREA).astype(np.float32).ravel()
            t -= t.mean()
            th[i] = t / (np.linalg.norm(t) + 1e-9)

    pairs = set()
    n = len(flat)
    for i in range(n):
        if not have[i]:
            continue
        ang = np.degrees(np.arccos(np.clip(D @ D[i], -1, 1)))
        same = clip == clip[i]
        df = np.abs(frame - frame[i])
        ok = np.array(have) & (np.arange(n) != i)
        near = ok & same & (df <= a.near) & (df > 0) & (ang < a.near_angle)
        rigmates = ok & same & (df == 0) & (ang < a.near_angle)      # same moment, other lens overlap
        sim = th @ th[i]
        far = ok & same & (df > a.near) & (ang < a.far_angle)
        other = ok & ~same
        picks = list(np.flatnonzero(near))
        if not a.rig:                 # locked views need no matches among themselves
            picks += list(np.flatnonzero(rigmates))
        for cand in (far, other):
            c = np.flatnonzero(cand)
            picks += list(c[np.argsort(-sim[c])[:a.similar]])
        for j in picks:
            pairs.add((min(i, int(j)), max(i, int(j))))
    with open(os.path.join(a.scene, "pairs.txt"), "w", newline="\n") as f:
        for i, j in sorted(pairs):
            f.write(f"{names[i]} {names[j]}\n")
    print(f"pairs: {len(pairs)} comparisons chosen for {sum(have)} pictures "
          f"({2 * len(pairs) / max(1, sum(have)):.0f} each, instead of {sum(have) - 1})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
