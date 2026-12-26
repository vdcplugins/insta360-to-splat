#!/usr/bin/env python3
# /// script
# requires-python = ">=3.9"
# dependencies = ["numpy"]
# ///
"""
Read the motion sensors recorded inside an Insta360 .insv file.

The camera writes its gyroscope and accelerometer (about 1000 readings a
second) and the exact time of every video frame into a block at the end of
the file. This reads them.

  insv_imu.py <video.insv>      print a short summary

As a module: read(path) -> dict with
  t        reading times, seconds
  gyro     turn rate, radians/second, sensor axes       (N x 3)
  accel    acceleration in g, sensor axes               (N x 3)
  frame_t  time of each video frame, seconds
or None if the file has no such block.
"""
import struct
import sys

import numpy as np

MAGIC = bytes.fromhex("8db42d694ccc418790edff439fe026bf")
GYRO_SCALE = np.radians(2000.0) / 32768.0      # full scale 2000 degrees/second
ACCEL_SCALE = 1.0 / 1025.7                     # counts per g, measured


def read(path):
    with open(path, "rb") as f:
        f.seek(0, 2)
        size = f.tell()
        if size < 78:
            return None
        f.seek(size - 78)
        foot = f.read(78)
        if foot[-32:] != MAGIC.hex().encode() and MAGIC not in foot and foot[-16:] != MAGIC:
            return None
        tlen = struct.unpack("<I", foot[38:42])[0]
        if not 78 < tlen <= size:
            return None
        f.seek(size - tlen)
        tr = f.read(tlen)
    # Newer files: the record just before the footer is a table of contents,
    # 10 bytes per entry: record id, length, offset from the start of the block.
    pos = tlen - 72                              # the footer proper is 72 bytes
    rid, rlen = struct.unpack("<HI", tr[pos - 6:pos])
    recs = {}
    if rid == 0 and rlen % 10 == 0 and rlen <= pos - 6:
        tab = tr[pos - 6 - rlen:pos - 6]
        for i in range(0, rlen, 10):
            k, ln, off = struct.unpack("<HII", tab[i:i + 10])
            if ln and off + ln <= tlen:
                recs[k] = tr[off:off + ln]
    else:                                       # older files: walk backwards
        while pos > 6:
            rid, rlen = struct.unpack("<HI", tr[pos - 6:pos])
            if rlen <= 0 or rlen > pos - 6:
                break
            recs.setdefault(rid, tr[pos - 6 - rlen:pos - 6])
            pos -= 6 + rlen
    if 3 not in recs or len(recs[3]) < 20:
        return None
    b = recs[3]
    g = np.frombuffer(b[:len(b) // 20 * 20], dtype=np.dtype([("t", "<u8"), ("v", "<u2", 6)]))
    raw = g["v"].astype(np.float64) - 32768.0
    out = {"t": g["t"].astype(np.float64) * 1e-6,
           "accel": raw[:, :3] * ACCEL_SCALE, "gyro": raw[:, 3:] * GYRO_SCALE,
           "frame_t": None}
    if 4 in recs and len(recs[4]) >= 16:
        e = np.frombuffer(recs[4][:len(recs[4]) // 16 * 16], dtype=np.dtype([("t", "<u8"), ("x", "<f8")]))
        out["frame_t"] = e["t"].astype(np.float64) * 1e-6
    return out


if __name__ == "__main__":
    d = read(sys.argv[1]) if len(sys.argv) == 2 else sys.exit(__doc__)
    if d is None:
        sys.exit("no motion-sensor block found in this file")
    dur = d["t"][-1] - d["t"][0]
    print(f"{len(d['t'])} readings over {dur:.1f} s ({len(d['t']) / max(dur, 1e-9):.0f} per second)")
    print("frames with a recorded time:", 0 if d["frame_t"] is None else len(d["frame_t"]))
    print("gravity felt, in g:", np.round(np.linalg.norm(np.median(d["accel"], 0)), 3))
    print("fastest turn, degrees/second:", np.round(np.degrees(np.abs(d["gyro"]).max()), 0))
