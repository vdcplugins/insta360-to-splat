#!/usr/bin/env python3
# /// script
# requires-python = ">=3.9"
# dependencies = ["numpy", "opencv-python-headless"]
# ///
"""
Step 1 of 3: turn Insta360 360-degree video into sharp, seam-free still images.

What it does, per video:
  1. score   - measure the sharpness of EVERY frame (variance of the Laplacian
               on a small grayscale copy).
  2. select  - keep only the sharpest frame in each block of frames, so walking
               blur is thrown away and the frame count stays manageable.
  3. project - cut each kept frame into ordinary "flat" perspective views,
               taken from ONE lens at a time. Nothing ever crosses the line
               where the two lenses meet, so there is no stitching seam.
               If the camera is one whose lens shape has been measured
               (scripts/lenses.json), the views are cut with that shape;
               otherwise with an ideal fisheye, which is close but not exact.

Input formats (detected automatically, override with --layout):
  dual      one .insv holding two video streams, one per lens   (tested)
  pair      two .insv files, ..._00_... and ..._10_..., one per lens
  sbs       one .insv with both fisheye circles side by side
  equirect  a stitched 2:1 panorama video (.mp4 exported from Insta360 Studio)

Output: <out>/images/*.jpg, plus <out>/extract.json describing the run.
"""
import argparse
import glob
import json
import os
import shutil
import struct
import subprocess
import sys
import zlib

import numpy as np

FFMPEG = os.environ.get("FFMPEG") or shutil.which("ffmpeg")
FFPROBE = os.environ.get("FFPROBE") or shutil.which("ffprobe")

# Views cut from a stitched panorama: 6 around the horizon + 6 angled up.
# (yaw, pitch) in degrees. Nothing aims down.
EQUIRECT_VIEWS = [
    (0, 0), (60, 0), (120, 0), (180, 0), (-120, 0), (-60, 0),
    (30, 50), (90, 50), (150, 50), (-150, 50), (-90, 50), (-30, 50),
]


def lens_views(hfov, low=True, scene="interior"):
    """View directions (yaw, pitch) cut from ONE fisheye lens.

    A view centred M degrees off the lens axis reaches M + hfov/2 at its edge.
    That is kept a few degrees inside the lens's ~96.5 degree usable radius so
    there are no black corners.

    interior: for rooms. Three level views, two angled up at the top of the
              walls and the ceiling, three angled down at the floor and the
              lower walls. The downward ones see the person holding the
              camera, which the exclusion cone masks out.
    overhead: for spaces where the subject is above (exposed structure,
              ducts, trusses). Biased up, with two shallow downward views.
    """
    half = hfov / 2.0
    m = 92.0 - half
    h = min(50.0, m)
    du = round(0.70 * h, 1)
    if scene == "overhead":
        views = [(0.0, 0.0), (h, 0.0), (-h, 0.0), (0.0, h), (du, du), (-du, du)]
        down = [(round(0.50 * h, 1), -18.0), (-round(0.50 * h, 1), -18.0)]
    else:
        views = [(0.0, 0.0), (h, 0.0), (-h, 0.0), (du, du), (-du, du)]
        d = min(45.0, m)
        down = [(0.0, -d), (round(0.7 * h, 1), -25.0), (-round(0.7 * h, 1), -25.0)]
    return views + (down if low else [])


def write_gray_png(path, img):
    """Minimal 8-bit grayscale PNG writer (no image library needed)."""
    h, w = img.shape
    raw = b"".join(b"\x00" + img[y].tobytes() for y in range(h))

    def chunk(tag, data):
        body = tag + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)

    with open(path, "wb") as f:
        f.write(b"\x89PNG\r\n\x1a\n"
                + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 0, 0, 0, 0))
                + chunk(b"IDAT", zlib.compress(raw, 6))
                + chunk(b"IEND", b""))


def cone_mask(pitch, hfov, size, cone):
    """Mask for one view: 0 (ignore) where the pixel looks into the cone of
    `cone` degrees around straight down, 255 (keep) elsewhere.

    The person holding the camera is always in the same place relative to
    it: below. Each view's direction is known, so the pixels that look down
    at them can be worked out exactly, once, and reused for every frame.
    Only the view's pitch matters; turning left or right does not change how
    far below the horizon a pixel looks.
    """
    f = (size / 2.0) / np.tan(np.radians(hfov / 2.0))
    c = (size - 1) / 2.0
    u, v = np.meshgrid(np.arange(size) - c, np.arange(size) - c)
    x, y, z = u / f, -v / f, np.ones_like(u, dtype=np.float64)     # y is up
    p = np.radians(pitch)
    up = (np.cos(p) * y + np.sin(p) * z) / np.sqrt(x * x + y * y + z * z)
    from_nadir = np.degrees(np.arccos(np.clip(-up, -1.0, 1.0)))
    return np.where(from_nadir < cone, 0, 255).astype(np.uint8)


def write_masks(out, slots, hfov, size, cone):
    """One mask per image in <out>/masks/, named <image>.png.

    Black = ignore. COLMAP reads these when finding features and Brush when
    training, so whatever is under the camera neither confuses the camera
    solve nor ends up in the splat. Returns the share of pixels masked.
    """
    images_dir, masks_dir = os.path.join(out, "images"), os.path.join(out, "masks")
    if os.path.isdir(masks_dir):
        shutil.rmtree(masks_dir)
    os.makedirs(masks_dir)
    cache, masked, total = {}, 0, 0
    for i, (_, pitch, _) in enumerate(slots):
        key = round(pitch, 3)
        if key not in cache:
            tmp = os.path.join(masks_dir, f"_slot_{len(cache):02d}.png")
            m = cone_mask(pitch, hfov, size, cone)
            write_gray_png(tmp, m)
            cache[key] = (tmp, float((m == 0).mean()))
    for name in sorted(os.listdir(images_dir)):
        slot = int(name.rsplit("_s", 1)[1].split(".")[0])
        src, frac = cache[round(slots[slot][1], 3)]
        shutil.copyfile(src, os.path.join(masks_dir, name + ".png"))
        masked += frac
        total += 1
    for tmp, _ in cache.values():
        os.remove(tmp)
    return masked / max(1, total)


def die(msg):
    print(f"\nERROR: {msg}\n", file=sys.stderr)
    sys.exit(1)


def probe(path):
    """Return the video streams of a file as a list of dicts."""
    out = subprocess.run(
        [FFPROBE, "-v", "error", "-select_streams", "v",
         "-show_entries", "stream=width,height,r_frame_rate,nb_frames",
         "-of", "json", path],
        capture_output=True, text=True)
    if out.returncode != 0:
        die(f"could not read {path}:\n{out.stderr.strip()}")
    streams = json.loads(out.stdout).get("streams", [])
    for s in streams:
        num, _, den = s.get("r_frame_rate", "30/1").partition("/")
        s["fps"] = float(num) / float(den or 1)
    return streams


def sibling_lens_file(path):
    """Insta360 two-file recordings: VID_..._00_NNN.insv + VID_..._10_NNN.insv."""
    d, name = os.path.split(path)
    if "_00_" in name:
        other = os.path.join(d, name.replace("_00_", "_10_", 1))
        if os.path.exists(other):
            return other
    return None


def detect_layout(path):
    """Work out how the two lenses are stored. Returns (layout, [input files])."""
    streams = probe(path)
    if not streams:
        die(f"{os.path.basename(path)} has no video in it.")
    ext = os.path.splitext(path)[1].lower()
    w, h = streams[0]["width"], streams[0]["height"]
    if len(streams) >= 2:
        return "dual", [path]
    sib = sibling_lens_file(path)
    if sib:
        return "pair", [path, sib]
    if abs(w - 2 * h) <= 16:
        return ("sbs" if ext == ".insv" else "equirect"), [path]
    if ext == ".insv":
        die(f"{os.path.basename(path)} holds only one lens ({w}x{h}) and its "
            f"partner file (the same name with _10_ instead of _00_) is not "
            f"next to it. Copy both files from the camera.")
    die(f"{os.path.basename(path)} is {w}x{h}, which looks like an ordinary "
        f"flat video rather than 360 footage. This tool needs the .insv file "
        f"straight off the camera, or a 2:1 360 export.")


def laplacian_var(img):
    """Sharpness score: variance of the 4-neighbour Laplacian."""
    a = img.astype(np.float32)
    lap = (a[:-2, 1:-1] + a[2:, 1:-1] + a[1:-1, :-2] + a[1:-1, 2:]
           - 4.0 * a[1:-1, 1:-1])
    return float(lap.var())


def score_sharpness(path, start, dur, w=480):
    """Sharpness of every frame of the first video stream.

    Index i of the result is frame i of the clip (counted from --start).
    """
    cmd = [FFMPEG, "-v", "error"]
    if start:
        cmd += ["-ss", f"{start:.4f}"]
    if dur:
        cmd += ["-t", f"{dur:.4f}"]
    cmd += ["-i", path, "-map", "0:v:0", "-vf", f"scale={w}:{w},format=gray",
            "-f", "rawvideo", "-pix_fmt", "gray", "-"]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE)
    fsize = w * w
    scores = []
    while True:
        buf = proc.stdout.read(fsize)
        if len(buf) < fsize:
            break
        scores.append(laplacian_var(np.frombuffer(buf, np.uint8).reshape(w, w)))
        if len(scores) % 1500 == 0:
            print(f"    ... {len(scores)} frames scored", flush=True)
    proc.wait()
    return np.array(scores)


def select_frames(scores, window, min_frac):
    """Sharpest frame per `window` block; skip blocks that are blurry throughout."""
    thresh = float(np.median(scores)) * min_frac
    keep, dropped = [], 0
    for s in range(0, len(scores), window):
        seg = scores[s:s + window]
        best = s + int(np.argmax(seg))
        if scores[best] < thresh:
            dropped += 1
            continue
        keep.append(best)
    return keep, dropped


def camera_name(path, known):
    """Which known camera made this file? Insta360 files end with a block of
    settings that includes the model name."""
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - (1 << 20)))
            tail = f.read()
    except OSError:
        return None
    for name in sorted(known, key=len, reverse=True):
        if name.encode() in tail:
            return name
    return None


def view_rotation(yaw, pitch):
    """Lens-frame ray -> view-frame ray (x right, y down, z forward).
    Must stay identical to the one in rig.py."""
    y, p = np.radians(-yaw), np.radians(-pitch)
    ry = np.array([[np.cos(y), 0, np.sin(y)], [0, 1, 0], [-np.sin(y), 0, np.cos(y)]])
    rx = np.array([[1, 0, 0], [0, np.cos(p), -np.sin(p)], [0, np.sin(p), np.cos(p)]])
    return rx @ ry


def lens_maps(views, lens, src_w, hfov, size):
    """For each view, where in the fisheye frame every output pixel comes from."""
    k = src_w / float(lens["width"])
    f = (size / 2.0) / np.tan(np.radians(hfov / 2.0))
    c = (size - 1) / 2.0
    ys, xs = np.mgrid[0:size, 0:size]
    ray = np.stack([(xs - c) / f, (ys - c) / f, np.ones_like(xs, float)], -1).reshape(-1, 3)
    maps = []
    for li, P in enumerate(lens["lens"]):
        fx, fy, cx, cy = [v * k for v in P[:4]]
        k1, k2, k3, k4 = P[4:]
        for yaw, pitch in views:
            X = ray @ view_rotation(yaw, pitch)          # = R^T applied to each ray
            r = np.hypot(X[:, 0], X[:, 1])
            th = np.arctan2(r, X[:, 2])
            t2 = th * th
            thd = th * (1 + t2 * (k1 + t2 * (k2 + t2 * (k3 + t2 * k4))))
            sc = np.where(r > 1e-12, thd / np.maximum(r, 1e-12), 1.0)
            mx = (fx * X[:, 0] * sc + cx - 0.5).reshape(size, size).astype(np.float32)
            my = (fy * X[:, 1] * sc + cy - 0.5).reshape(size, size).astype(np.float32)
            maps.append((mx, my))
    return maps


def cut_with_lens(inputs, layout, keep, fps, start, images_dir, prefix, lens,
                  views, hfov, size, chunk=20):
    """Cut the kept frames into views using a measured lens shape.

    ffmpeg hands over each kept frame of each lens untouched; the views are
    then cut here, so the measured lens shape can be used exactly.
    """
    import cv2
    sources, prefix_chains = lens_sources(layout)
    nv = len(views)
    maps = None
    keep = sorted(keep)
    for c0 in range(0, len(keep), chunk):
        grp = keep[c0:c0 + chunk]
        k0 = grp[0]
        seek = start + max(0.0, (k0 - 0.5) / fps)
        span = (grp[-1] - k0 + 2) / fps
        sel = "+".join(f"eq(n\\,{k - k0})" for k in grp)
        parts, tail = list(prefix_chains), []
        for li, src in enumerate(sources):
            parts.append(f"{src}select='{sel}'[r{li}]")
            tail += ["-map", f"[r{li}]", "-fps_mode", "passthrough",
                     os.path.join(images_dir, f"_raw_l{li}_%04d.png")]
        cmd = [FFMPEG, "-y", "-v", "error"]
        for path in inputs:
            if seek > 0:
                cmd += ["-ss", f"{seek:.4f}"]
            cmd += ["-t", f"{span:.4f}", "-i", path]
        subprocess.run(cmd + ["-filter_complex", ";".join(parts)] + tail, check=True)
        for li in range(len(sources)):
            raws = sorted(glob.glob(os.path.join(images_dir, f"_raw_l{li}_*.png")))
            for fi, rp in enumerate(raws):
                raw = cv2.imread(rp)
                if maps is None:
                    maps = lens_maps(views, lens, raw.shape[1], hfov, size)
                for i in range(nv):
                    slot = li * nv + i
                    mx, my = maps[slot]
                    out = cv2.remap(raw, mx, my, cv2.INTER_CUBIC, borderMode=cv2.BORDER_CONSTANT)
                    cv2.imwrite(os.path.join(images_dir, f"{prefix}_f{c0 + fi + 1:05d}_s{slot:02d}.jpg"),
                                out, [cv2.IMWRITE_JPEG_QUALITY, 96])
                os.remove(rp)
        print(f"    ... {min(c0 + chunk, len(keep))}/{len(keep)} frames cut into views", flush=True)
    return len(sources) * nv


def lens_sources(layout):
    """Filtergraph pieces that yield one labelled stream per lens.

    Returns (list of source labels, prefix filter chains or []).
    `SEL` is replaced by the select filter later.
    """
    if layout == "dual":
        return ["[0:v:0]", "[0:v:1]"], []
    if layout == "pair":
        return ["[0:v:0]", "[1:v:0]"], []
    if layout == "sbs":
        return ["[lensA]", "[lensB]"], [
            "[0:v:0]split=2[sbsA][sbsB]",
            "[sbsA]crop=iw/2:ih:0:0[lensA]",
            "[sbsB]crop=iw/2:ih:iw/2:0[lensB]",
        ]
    return ["[0:v:0]"], []          # equirect: one source


def extract_clip(inputs, layout, keep, fps, start, images_dir, prefix,
                 ih_fov, hfov, size, quality, low=True, scene="interior", chunk=50,
                 lens=None):
    """Reproject the kept frames of one clip into flat views.

    ffmpeg's expression parser gives up above ~100 select terms, so the kept
    list is handled 50 frames at a time. Each pass seeks straight to its own
    part of the clip, so a long video is not decoded from the start every time.
    """
    if layout == "equirect":
        views, proj = EQUIRECT_VIEWS, "v360=e:flat"
    else:
        views = lens_views(hfov, low, scene)
        if lens:
            return cut_with_lens(inputs, layout, keep, fps, start, images_dir,
                                 prefix, lens, views, hfov, size)
        proj = f"v360=fisheye:flat:ih_fov={ih_fov}:iv_fov={ih_fov}"
    sources, prefix_chains = lens_sources(layout)
    nv = len(views)
    keep = sorted(keep)
    done = 0
    for c0 in range(0, len(keep), chunk):
        grp = keep[c0:c0 + chunk]
        k0 = grp[0]
        # Seek to half a frame before the first wanted frame; it then becomes n=0.
        seek = start + max(0.0, (k0 - 0.5) / fps)
        span = (grp[-1] - k0 + 2) / fps
        sel = "+".join(f"eq(n\\,{k - k0})" for k in grp)
        parts, tail = list(prefix_chains), []
        for li, src in enumerate(sources):
            labels = "".join(f"[l{li}v{i}]" for i in range(nv))
            parts.append(f"{src}select='{sel}',split={nv}{labels}")
            for i, (yaw, pitch) in enumerate(views):
                slot = li * nv + i
                parts.append(
                    f"[l{li}v{i}]{proj}:yaw={yaw}:pitch={pitch}:"
                    f"h_fov={hfov}:v_fov={hfov}:w={size}:h={size}[o{slot}]")
                tail += ["-map", f"[o{slot}]", "-fps_mode", "passthrough",
                         "-q:v", str(quality),
                         os.path.join(images_dir, f"_tmp_s{slot:02d}_%04d.jpg")]
        cmd = [FFMPEG, "-y", "-v", "error"]
        for path in inputs:
            if seek > 0:
                cmd += ["-ss", f"{seek:.4f}"]
            cmd += ["-t", f"{span:.4f}", "-i", path]
        cmd += ["-filter_complex", ";".join(parts)] + tail
        subprocess.run(cmd, check=True)
        nslots = len(sources) * nv
        for slot in range(nslots):
            tmps = sorted(glob.glob(os.path.join(images_dir, f"_tmp_s{slot:02d}_*.jpg")))
            for li, src in enumerate(tmps):
                os.replace(src, os.path.join(
                    images_dir, f"{prefix}_f{c0 + li + 1:05d}_s{slot:02d}.jpg"))
        done += len(grp)
        print(f"    ... {done}/{len(keep)} frames cut into views", flush=True)
    return len(sources) * nv


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("videos", nargs="+", help="one or more 360 videos of the SAME place")
    ap.add_argument("--out", required=True, help="scene folder")
    ap.add_argument("--rate", type=float, default=2.0,
                    help="frames to keep per second of video (default 2)")
    ap.add_argument("--max-frames", type=int, default=200,
                    help="upper limit on kept frames across all videos; the "
                         "rate is lowered automatically to stay under it")
    ap.add_argument("--min-frames", type=int, default=40,
                    help="for short videos: raise the rate until at least this "
                         "many frames are kept (if the video has that many)")
    ap.add_argument("--min-frac", type=float, default=0.35,
                    help="skip a block whose sharpest frame is below this "
                         "fraction of the clip's median sharpness")
    ap.add_argument("--start", type=float, default=0.0, help="skip this many seconds")
    ap.add_argument("--dur", type=float, default=0.0, help="use only this many seconds (0 = all)")
    ap.add_argument("--layout", choices=["auto", "dual", "pair", "sbs", "equirect"],
                    default="auto")
    ap.add_argument("--hfov", type=float, default=85.0, help="field of view of each cut view")
    ap.add_argument("--size", type=int, default=1200, help="pixel size of each square view")
    ap.add_argument("--ih-fov", type=float, default=193.0, help="fisheye lens field of view")
    ap.add_argument("--quality", type=int, default=2, help="JPEG quality, 2 (best) to 31")
    ap.add_argument("--scene", choices=["interior", "overhead"], default="interior",
                    help="interior = rooms (level, up and down views); overhead = "
                         "the subject is above, e.g. exposed structure (biased up)")
    ap.add_argument("--exclude-cone", type=float, default=0.0,
                    help="ignore everything within this many degrees of straight "
                         "down (where the camera holder is). 40 suits a camera on "
                         "a stick overhead; 60 or more if it was hand-held at "
                         "head height. 0 = off")
    ap.add_argument("--no-low-views", action="store_true",
                    help="leave out the two downward-angled views per lens (use "
                         "when the person holding the camera shows up in them)")
    ap.add_argument("--ideal-lens", action="store_true",
                    help="ignore the measured lens shape for this camera and cut "
                         "views with an ideal fisheye (also turns off the rig lock)")
    ap.add_argument("--score-only", action="store_true",
                    help="report sharpness and frame counts, write no images")
    args = ap.parse_args()

    if not FFMPEG or not FFPROBE:
        die("ffmpeg is not installed. Run ./setup.sh first.")

    # Drop second-lens files and low-res previews if they were passed in too.
    videos = []
    for v in args.videos:
        name = os.path.basename(v)
        if name.upper().startswith("LRV_"):
            print(f"[skip] {name} (low-resolution preview file)")
            continue
        if "_10_" in name and os.path.exists(os.path.join(
                os.path.dirname(v), name.replace("_10_", "_00_", 1))):
            continue
        if not os.path.exists(v):
            die(f"file not found: {v}")
        videos.append(v)
    if not videos:
        die("no usable videos given.")
    videos.sort(key=os.path.basename)

    os.makedirs(args.out, exist_ok=True)
    table = os.path.join(os.path.dirname(os.path.abspath(__file__)), "lenses.json")
    lenses = {k: v for k, v in json.load(open(table)).items() if not k.startswith("_")} \
        if os.path.exists(table) else {}
    clips = []
    for ci, v in enumerate(videos, start=1):
        layout, inputs = (detect_layout(v) if args.layout == "auto"
                          else (args.layout, [v] + ([sibling_lens_file(v)]
                                                    if args.layout == "pair" else [])))
        fps = probe(v)[0]["fps"]
        print(f"[score] {os.path.basename(v)}  ({layout}, {fps:.2f} fps) ...", flush=True)
        scores = score_sharpness(v, args.start, args.dur)
        if len(scores) == 0:
            die(f"no frames could be read from {os.path.basename(v)}.")
        pct = np.percentile(scores, [5, 50, 95])
        print(f"[score] {len(scores)} frames, {len(scores) / fps:.0f} s | sharpness "
              f"p5={pct[0]:.0f} median={pct[1]:.0f} p95={pct[2]:.0f}")
        clips.append({"video": v, "layout": layout, "inputs": inputs, "fps": fps,
                      "scores": scores, "prefix": f"v{ci:02d}",
                      "camera": None if layout == "equirect" else camera_name(v, lenses)})

    # The measured lens shape is used only if every clip is from a camera we
    # have one for (and the same one), so all pictures share one geometry.
    cams = {c["camera"] for c in clips}
    lens_name = cams.pop() if len(cams) == 1 and not args.ideal_lens else None
    lens = lenses.get(lens_name) if lens_name else None
    if lens:
        print(f"[lens] {lens_name}: using its measured lens shape")
    else:
        lens_name = None
        print("[lens] no measured lens shape for this camera; using an ideal fisheye")

    # One frame per `window` source frames; widen the window to respect --max-frames.
    def run_select(scale):
        total = 0
        for c in clips:
            c["window"] = max(1, int(round(scale * c["fps"] / args.rate)))
            c["keep"], c["dropped"] = select_frames(c["scores"], c["window"], args.min_frac)
            total += len(c["keep"])
        return total

    scale = 1.0
    total = run_select(scale)
    while total > args.max_frames:
        scale *= max(1.05, total / args.max_frames)
        total = run_select(scale)
    # Short video: sample more densely so there is enough to reconstruct from.
    while total < args.min_frames and any(c["window"] > 1 for c in clips):
        scale *= min(0.9, total / args.min_frames)
        total = run_select(scale)
    for c in clips:
        print(f"[select] {os.path.basename(c['video'])}: keeping {len(c['keep'])} frames "
              f"(1 per {c['window']} = every {c['window'] / c['fps']:.2f} s), "
              f"{c['dropped']} blurry blocks skipped")
    if scale > 1.0:
        print(f"[select] rate lowered to stay under --max-frames {args.max_frames}")
    elif scale < 1.0:
        print(f"[select] short video: rate raised to reach about {args.min_frames} frames")

    views_per_frame = (len(EQUIRECT_VIEWS) if clips[0]["layout"] == "equirect"
                       else 2 * len(lens_views(args.hfov, not args.no_low_views, args.scene)))
    print(f"[select] total {total} frames -> about {total * views_per_frame} images")

    # Direction of every view slot, as [yaw, pitch, lens]; used to choose
    # which image pairs are worth matching.
    if clips[0]["layout"] == "equirect":
        slots = [[y, p, 0] for (y, p) in EQUIRECT_VIEWS]
    else:
        ring = lens_views(args.hfov, not args.no_low_views, args.scene)
        slots = [[y, p, lens] for lens in (0, 1) for (y, p) in ring]
    summary = {
        "frames": total, "views_per_frame": views_per_frame, "slots": slots,
        "hfov": args.hfov, "size": args.size, "lens_model": lens_name,
        "clips": [{"video": os.path.basename(c["video"]), "layout": c["layout"],
                   "fps": c["fps"], "source_frames": len(c["scores"]),
                   "start": args.start, "prefix": c["prefix"],
                   "window": c["window"], "kept": len(c["keep"]),
                   "keep": c["keep"]} for c in clips],
    }
    if args.score_only:
        print("[score-only] stopping here, no images written.")
        return

    images_dir = os.path.join(args.out, "images")
    os.makedirs(images_dir, exist_ok=True)
    for old in glob.glob(os.path.join(images_dir, "*.jpg")):
        os.remove(old)
    for c in clips:
        print(f"[cut] {os.path.basename(c['video'])} ...", flush=True)
        extract_clip(c["inputs"], c["layout"], c["keep"], c["fps"], args.start,
                     images_dir, c["prefix"], args.ih_fov, args.hfov, args.size,
                     args.quality, low=not args.no_low_views, scene=args.scene,
                     lens=lens)
    n = len(glob.glob(os.path.join(images_dir, "*.jpg")))
    summary["images"] = n
    summary["exclude_cone"] = args.exclude_cone
    if args.exclude_cone > 0:
        share = write_masks(args.out, slots, args.hfov, args.size, args.exclude_cone)
        print(f"[mask] {args.exclude_cone:g} degree cone below the camera masked out "
              f"({share * 100:.0f}% of all pixels)")
    elif os.path.isdir(os.path.join(args.out, "masks")):
        shutil.rmtree(os.path.join(args.out, "masks"))
    with open(os.path.join(args.out, "extract.json"), "w") as f:
        json.dump(summary, f, indent=1)
    print(f"[done] {total} frames -> {n} images in {images_dir}")


if __name__ == "__main__":
    main()
