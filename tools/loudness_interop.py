#!/usr/bin/env python3
"""Compare mono and multichannel fixtures against a local FFmpeg ebur128 filter."""
import csv
import json
import math
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import wave


def stepped(path, rate):
    # Include separate passages above the relative gate, below it, and
    # below the absolute gate. The last second reintroduces a loud signal.
    amplitudes = (.005, .4, .4, .0001, .01, .2)
    with wave.open(str(path), "wb") as writer:
        writer.setparams((1, 2, rate, 0, "NONE", ""))
        period = [math.sin(math.tau * 997 * n / rate) for n in range(rate)]
        for gain in amplitudes:
            writer.writeframes(struct.pack(f"<{rate}h", *(round(32767 * gain * x) for x in period)))


def compare(command, ffmpeg, path, tmp, mode="signal", floating=False):
    report = tmp / "levels.json"
    table = tmp / "history.csv"
    extra = ["--allow-float"] if floating else []
    subprocess.run([command, path, *extra, "--loudness-mode", mode, "--loudness", report, "--loudness-history", table,
                    "--quiet", "--force"], check=True, timeout=30)
    summary = json.loads(report.read_bytes())
    with table.open(newline="") as file:
        rows = list(csv.DictReader(file))
    raw = subprocess.run([ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "info",
                          "-i", path, "-af", "ebur128=metadata=1,ametadata=mode=print",
                          "-f", "null", "-"], capture_output=True, check=True, timeout=30)
    other = {key: [float(x) for x in re.findall(rb"lavfi\.r128\." + key + rb"=([-.\d]+)", raw.stderr)]
             for key in (b"M", b"S", b"I")}
    if any(len(values) != len(rows) for values in other.values()):
        raise ValueError(f"Clock mismatch in {path.name}")
    errors = []
    for key, field in ((b"M", "momentary_lufs"), (b"S", "short_term_lufs")):
        errors.extend(abs(float(row[field]) - x) for row, x in zip(rows, other[key]) if row[field])
    integrated = abs(other[b"I"][-1] - summary["integrated_lufs"])
    peak = max(errors)
    print(f"{path.name}: {len(errors)} windows, max {peak:.6f} LU, integrated delta {integrated:.6f} LU")
    if peak > .001 or integrated > .02:
        raise ValueError("Unexpected loudness disagreement")
    return len(errors)


def main():
    command = Path(sys.argv[1] if len(sys.argv) > 1 else "./sweepglass").resolve()
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise SystemExit("This optional check needs an installed FFmpeg with ebur128")
    with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent) as work:
        root = Path(work)
        count = compare(command, ffmpeg, root.parent.parent / "examples" / "calls.wav", root)
        count += compare(command, ffmpeg, root.parent.parent / "examples" / "program.wav", root, "program")
        rendered = root.parent.parent / "examples" / "leveled.wav"
        count += compare(command, ffmpeg, rendered, root, "program", True)
        decoded = subprocess.check_output([ffmpeg, "-nostdin", "-v", "error", "-i", rendered,
                                           "-c:a", "pcm_f64le", "-f", "f64le", "-"], timeout=30)
        # The six-channel fixture uses the 80-byte extensible float64 RIFF header.
        if len(decoded) != 51200 * 6 * 8 or decoded != rendered.read_bytes()[80:]:
            raise ValueError("Normalized binary64 samples differ after independent decoding")
        print(f"FFmpeg recovered all {len(decoded)//8} normalized channel values exactly.")
        for rate in (8000, 16000, 44100, 48000, 96000):
            path = root / f"steps-{rate}.wav"
            stepped(path, rate)
            count += compare(command, ffmpeg, path, root)
        print(f"FFmpeg verified {count} window levels and eight integrated readings.")


if __name__ == "__main__":
    main()
