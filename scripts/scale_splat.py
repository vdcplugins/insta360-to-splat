#!/usr/bin/env python3
# /// script
# requires-python = ">=3.9"
# dependencies = ["numpy"]
# ///
"""
Resize a Gaussian splat .ply to real-world size.

A splat comes out of the camera solve in arbitrary units. Give one real
measurement and what it measures in the model, and every blob is moved and
resized to match:

  scale_splat.py in.ply out.ply --model 3.455 --real 3.181      # metres
  scale_splat.py in.ply out.ply --factor 0.921

Positions are multiplied by the factor and each blob's size (stored as a
logarithm) is shifted by log(factor). Colours, opacity and orientation are
untouched, so the picture is identical, just the right size.
"""
import argparse, math, sys
import numpy as np

def read_header(f):
    lines = []
    while True:
        l = f.readline()
        if not l: sys.exit("not a ply file")
        lines.append(l)
        if l.strip() == b"end_header": break
    return lines

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("src"); ap.add_argument("dst")
    ap.add_argument("--factor", type=float)
    ap.add_argument("--model", type=float, help="a length as measured in the splat")
    ap.add_argument("--real", type=float, help="the same length in the real world")
    a = ap.parse_args()
    k = a.factor if a.factor else (a.real / a.model if a.model and a.real else None)
    if not k: sys.exit("give --factor, or both --model and --real")
    with open(a.src, "rb") as f:
        hdr = read_header(f)
        if not any(l.startswith(b"format binary_little_endian") for l in hdr): sys.exit("only binary little-endian ply is supported")
        n = 0; props = []; in_vertex = False
        for l in hdr:
            p = l.split()
            if p[:1] == [b"element"]:
                in_vertex = p[1] == b"vertex"
                if in_vertex: n = int(p[2])
            elif p[:1] == [b"property"] and in_vertex:
                t = {b"float": "<f4", b"float32": "<f4", b"double": "<f8", b"uchar": "u1", b"uint8": "u1", b"int": "<i4", b"int32": "<i4", b"short": "<i2", b"ushort": "<u2", b"uint": "<u4"}[p[1]]
                props.append((p[2].decode(), t))
        v = np.fromfile(f, dtype=np.dtype(props), count=n); rest = f.read()
    names = v.dtype.names
    for c in ("x", "y", "z"): v[c] = v[c] * k
    sc = [c for c in names if c.startswith("scale_")]
    for c in sc: v[c] = v[c] + math.log(k)
    with open(a.dst, "wb") as f:
        f.writelines(hdr); v.tofile(f); f.write(rest)
    print(f"{n} splats, factor {k:.5f}, resized {len(sc)} size fields; extent now "
          + " x ".join("%.2f" % float(np.percentile(v[c], 99) - np.percentile(v[c], 1)) for c in ("x", "y", "z")))

if __name__ == "__main__":
    sys.exit(main())
