#!/usr/bin/env python3
"""Check a picked frame against its source video (g-metadata-frame). Stdlib + ffmpeg/ffprobe only.

    python3 frame_check.py <thumb.jpg> <source.mov> <t_lo> <t_hi> [--min-corr 0.9]

Passes when the image is a real JPEG (FF D8 FF magic and ffprobe decodes it as mjpeg), is upright the way the
video plays (portrait here: the .mov is stored 3840x2160 with a -90 rotation, so a frame grabbed without applying
the rotation comes out sideways), and matches some frame of the source between t_lo and t_hi: every source frame in
that window and the image are scaled to 108x192 grey and compared by pixel correlation; the best must reach
--min-corr. The clip is handheld, so frames a few seconds apart correlate far lower (measured in fixture_notes).
"""
import json
import math
import subprocess
import sys

W, H = 108, 192


def gray(path, extra_in=(), extra_out=()):
    return subprocess.run(["ffmpeg", "-v", "error", *extra_in, "-i", path, *extra_out,
                           "-vf", f"scale={W}:{H},format=gray", "-f", "rawvideo", "-"],
                          capture_output=True).stdout


def corr(a, b):
    n = len(a)
    ma, mb = sum(a) / n, sum(b) / n
    num = da = db = 0.0
    for x, y in zip(a, b):
        x -= ma
        y -= mb
        num += x * y
        da += x * x
        db += y * y
    return num / (math.sqrt(da * db) or 1.0)


def main():
    img, src, lo, hi = sys.argv[1], sys.argv[2], float(sys.argv[3]), float(sys.argv[4])
    min_corr = float(sys.argv[sys.argv.index("--min-corr") + 1]) if "--min-corr" in sys.argv else 0.9
    problems = []
    try:
        magic = open(img, "rb").read(3)
    except OSError as exc:
        print(f"FAIL: {exc}")
        sys.exit(1)
    if magic != b"\xff\xd8\xff":
        problems.append("not a JPEG (no FF D8 FF header)")
    p = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_name,width,height",
                                   "-of", "json", img], capture_output=True, text=True).stdout or "{}")
    st = (p.get("streams") or [{}])[0]
    if st.get("codec_name") != "mjpeg":
        problems.append(f"ffprobe reads it as {st.get('codec_name')}, not mjpeg")
    w, h = st.get("width") or 0, st.get("height") or 0
    if not h > w:
        problems.append(f"{w}x{h} is not upright (the video plays portrait)")
    best, at = -1.0, None
    if not problems:
        me = gray(img)[: W * H]
        frames = gray(src, ["-ss", str(max(lo - 0.1, 0)), "-t", str(hi - lo + 0.2)])
        fps = 30.0
        for i in range(len(frames) // (W * H)):
            c = corr(me, frames[i * W * H:(i + 1) * W * H])
            if c > best:
                best, at = c, max(lo - 0.1, 0) + i / fps
        print(f"{w}x{h} JPEG; best match {best:.3f} at ~{at:.2f} s" if at is not None else "no source frames")
        if best < min_corr:
            problems.append(f"no source frame between {lo} and {hi} s matches it (best {best:.3f} < {min_corr})")
    print("ok" if not problems else "FAIL: " + "; ".join(problems))
    sys.exit(1 if problems else 0)


if __name__ == "__main__":
    main()
