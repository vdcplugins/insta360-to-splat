#!/usr/bin/env python3
# /// script
# requires-python = ">=3.9"
# dependencies = ["numpy"]
# ///
"""
Rig lock: tell the camera solve that the views cut from one moment of video
are bolted together.

Every kept frame is cut into 16 views (8 per lens). They were all taken at
the same instant from one camera body, so their positions relative to each
other are known exactly. Solving them as one rigid unit, instead of 16 loose
cameras, removes ghosting and makes the solve several times faster. It only
works when the lens shape is known (scripts/lenses.json); with the wrong lens
shape the lock makes things worse, so it is skipped for unknown cameras.

  rig.py prepare <scene>     build rigimg/ (and rigmask/): the same pictures
                             arranged one folder per view direction, which is
                             how COLMAP is told what belongs together, plus
                             rig.json. Exits 3 if the scene cannot use a rig.
  rig.py flatten <model>     after the solve: put the ordinary picture names
                             back into the model (s03/v01_f00012.jpg ->
                             v01_f00012_s03.jpg).
"""
import json
import os
import re
import shutil
import struct
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
NAME = re.compile(r"^(.*)_s(\d+)(\.[A-Za-z]+)$")


def view_rotation(yaw, pitch):
    """Lens-frame ray -> view-frame ray (x right, y down, z forward)."""
    y, p = np.radians(-yaw), np.radians(-pitch)
    ry = np.array([[np.cos(y), 0, np.sin(y)], [0, 1, 0], [-np.sin(y), 0, np.cos(y)]])
    rx = np.array([[1, 0, 0], [0, np.cos(p), -np.sin(p)], [0, np.sin(p), np.cos(p)]])
    return rx @ ry


def quat(R):
    """Rotation matrix -> (w, x, y, z)."""
    t = np.trace(R)
    if t > 0:
        s = np.sqrt(t + 1) * 2
        q = [0.25 * s, (R[2, 1] - R[1, 2]) / s, (R[0, 2] - R[2, 0]) / s, (R[1, 0] - R[0, 1]) / s]
    else:
        i = int(np.argmax(np.diag(R)))
        j, k = (i + 1) % 3, (i + 2) % 3
        s = np.sqrt(1 + R[i, i] - R[j, j] - R[k, k]) * 2
        q = [0.0] * 4
        q[0] = (R[k, j] - R[j, k]) / s
        q[1 + i] = 0.25 * s
        q[1 + j] = (R[j, i] + R[i, j]) / s
        q[1 + k] = (R[k, i] + R[i, k]) / s
    return [float(v) for v in q]


def link(src, dst):
    try:
        os.link(src, dst)                 # no extra disk space
    except OSError:
        shutil.copyfile(src, dst)


def prepare(scene):
    ex = json.load(open(os.path.join(scene, "extract.json")))
    cam = ex.get("lens_model")
    if not cam:
        print("rig: no measured lens shape for this camera, solving views separately")
        return 3
    lens = json.load(open(os.path.join(HERE, "lenses.json")))[cam]
    R1 = np.array(lens["lens1_from_lens0"]["rotation"])
    C1 = np.array(lens["lens1_from_lens0"]["centre_m"])
    slots = ex["slots"]
    R0 = view_rotation(*slots[0][:2])      # the rig's reference is view 0
    cams = []
    for s, (yaw, pitch, li) in enumerate(slots):
        entry = {"image_prefix": f"s{s:02d}/"}
        if s == 0:
            entry["ref_sensor"] = True
        else:
            RL, C = (R1, C1) if li else (np.eye(3), np.zeros(3))
            R = view_rotation(yaw, pitch) @ RL @ R0.T
            entry["cam_from_rig_rotation"] = quat(R)
            entry["cam_from_rig_translation"] = [float(v) for v in -(view_rotation(yaw, pitch) @ RL @ C)]
        cams.append(entry)
    json.dump([{"cameras": cams}], open(os.path.join(scene, "rig.json"), "w"), indent=1)

    for d in ("rigimg", "rigmask"):
        shutil.rmtree(os.path.join(scene, d), ignore_errors=True)
    n = 0
    for name in sorted(os.listdir(os.path.join(scene, "images"))):
        m = NAME.match(name)
        if not m:
            continue
        sub, new = f"s{int(m.group(2)):02d}", m.group(1) + m.group(3)
        os.makedirs(os.path.join(scene, "rigimg", sub), exist_ok=True)
        link(os.path.join(scene, "images", name), os.path.join(scene, "rigimg", sub, new))
        mask = os.path.join(scene, "masks", name + ".png")
        if os.path.exists(mask):
            os.makedirs(os.path.join(scene, "rigmask", sub), exist_ok=True)
            link(mask, os.path.join(scene, "rigmask", sub, new + ".png"))
        n += 1
    print(f"rig: {len(slots)} views per moment locked together ({cam}), {n} pictures")
    return 0


def flatten(model):
    """Rewrite the picture names inside a COLMAP images.bin."""
    path = os.path.join(model, "images.bin")
    b = open(path, "rb").read()
    n = struct.unpack("<Q", b[:8])[0]
    out, o, changed = [b[:8]], 8, 0
    for _ in range(n):
        head = b[o:o + 64]                # id, rotation, position, camera id
        o += 64
        e = b.index(b"\0", o)
        name = b[o:e].decode()
        o = e + 1
        k = struct.unpack("<Q", b[o:o + 8])[0]
        body = b[o:o + 8 + 24 * k]
        o += 8 + 24 * k
        m = re.match(r"^s(\d+)/(.*)(\.[A-Za-z]+)$", name)
        if m:
            name = f"{m.group(2)}_s{m.group(1)}{m.group(3)}"
            changed += 1
        out += [head, name.encode() + b"\0", body]
    if o != len(b):
        sys.exit("rig: images.bin is not in the expected layout; left untouched")
    open(path, "wb").write(b"".join(out))
    print(f"rig: {changed} of {n} picture names restored")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] not in ("prepare", "flatten"):
        sys.exit(__doc__)
    sys.exit(prepare(sys.argv[2]) if sys.argv[1] == "prepare" else flatten(sys.argv[2]))
