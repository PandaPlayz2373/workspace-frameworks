#!/usr/bin/env python3
"""Check a cut clip against its source (f-transcribe-cut). Stdlib + ffmpeg/ffprobe only.

    python3 cut_check.py <cut.mp4> <source.mp4> <start_lo> <start_hi> [dur_lo dur_hi]

Passes when the cut has a video and an audio stream, lasts dur_lo..dur_hi seconds (default 19.5-20.5), and its
audio lines up with the source starting somewhere in [start_lo, start_hi]. The start is found by sliding the cut's
20 ms log-energy envelope along the source's and taking the best Pearson correlation, so re-encoding, a different
codec or a small fade does not matter, but a clip from the wrong place does.
"""
import json
import math
import subprocess
import sys
from array import array

HOP = 160  # 20 ms at 8 kHz


def probe(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration:stream=codec_type",
                        "-of", "json", path], capture_output=True, text=True)
    d = json.loads(r.stdout or "{}")
    kinds = {s.get("codec_type") for s in d.get("streams", [])}
    return float((d.get("format") or {}).get("duration") or 0), kinds


def envelope(path):
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-map", "0:a:0", "-ac", "1", "-ar", "8000",
                          "-f", "s16le", "-"], capture_output=True).stdout
    a = array("h")
    a.frombytes(raw[: len(raw) // 2 * 2])
    env = []
    for i in range(0, len(a) - HOP + 1, HOP):
        s = 0
        for v in a[i:i + HOP]:
            s += v * v
        env.append(math.log10(s / HOP + 1.0))
    return env


def best_offset(cut, src):
    n = len(cut)
    mc = sum(cut) / n
    dc = [x - mc for x in cut]
    nc = math.sqrt(sum(x * x for x in dc)) or 1.0
    best, at = -2.0, 0
    for k in range(0, len(src) - n + 1):
        w = src[k:k + n]
        mw = sum(w) / n
        num = 0.0
        den = 0.0
        for x, y in zip(dc, w):
            y -= mw
            num += x * y
            den += y * y
        r = num / (nc * (math.sqrt(den) or 1.0))
        if r > best:
            best, at = r, k
    return at * HOP / 8000.0, best


def main():
    cut, src, lo, hi = sys.argv[1], sys.argv[2], float(sys.argv[3]), float(sys.argv[4])
    dlo, dhi = (float(sys.argv[5]), float(sys.argv[6])) if len(sys.argv) > 6 else (19.5, 20.5)
    dur, kinds = probe(cut)
    problems = []
    if not {"video", "audio"} <= kinds:
        problems.append(f"streams {sorted(k for k in kinds if k)} (needs video and audio)")
    if not dlo <= dur <= dhi:
        problems.append(f"duration {dur:.2f} s (needs {dlo}-{dhi})")
    if "audio" in kinds:
        ce, se = envelope(cut), envelope(src)
        # the first 4 s are enough to place it and keep this fast
        start, r = best_offset(ce[:200], se)
        print(f"cut starts at {start:.2f} s in the source (correlation {r:.2f}); duration {dur:.2f} s")
        if r < 0.8:
            problems.append(f"audio does not match the source anywhere (best correlation {r:.2f})")
        elif not lo <= start <= hi:
            problems.append(f"starts at {start:.2f} s, expected {lo}-{hi} s")
    print("ok" if not problems else "FAIL: " + "; ".join(problems))
    sys.exit(1 if problems else 0)


if __name__ == "__main__":
    main()
