#!/usr/bin/env python3
"""Optional local FFprobe check of WAV cue IDs, sample offsets and PCM lengths."""

from fractions import Fraction
import json
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import wave


def probe(ffprobe, path, wanted, frames, channels, expected_rate=16384, codec="pcm_s32le"):
    args = [ffprobe, "-v", "error", "-of", "json", "-show_chapters", "-show_streams", str(path)]
    info = json.loads(subprocess.check_output(args, timeout=20))
    stream, = info["streams"]
    if int(stream["channels"]) != channels or stream["codec_name"] != codec:
        raise ValueError(f"{path.name} has unexpected PCM geometry")
    rate = int(stream["sample_rate"])
    if rate != expected_rate or Fraction(stream["time_base"]) * int(stream["duration_ts"]) * rate != frames:
        raise ValueError(f"{path.name} has the wrong duration or rate")
    # Readers may invent chapter ends for point markers or reorder ties.
    got = sorted((int(item["id"]), int(item["start"]) * Fraction(item["time_base"]) * rate)
                 for item in info.get("chapters", []))
    if got != sorted(wanted):
        raise ValueError(f"{path.name} expected {wanted}, got {got}")
    return len(got)


def stereo(source, target):
    with wave.open(str(source), "rb") as reader:
        samples = struct.unpack("<10240h", reader.readframes(10240))
    with wave.open(str(target), "wb") as writer:
        writer.setparams((2, 2, 16384, 0, "NONE", ""))
        writer.writeframes(b"".join(struct.pack("<hh", x, -x) for x in samples))
    cues = source.read_bytes()[-156:]
    if cues[:4] != b"cue ":
        raise ValueError("unexpected demo fixture")
    data = target.read_bytes() + cues
    target.write_bytes(data[:4] + struct.pack("<I", len(data) - 8) + data[8:])


def main():
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        raise SystemExit("Optional check needs an installed ffprobe")
    binary = Path(sys.argv[1] if len(sys.argv) > 1 else "./sweepglass").resolve()
    example = Path(__file__).resolve().parents[1] / "examples" / "cue-notes.wav"
    wanted = [(15, 0), (90, 0), (4, 2048), (0, 4096)]
    total = 0
    with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent) as tmp:
        source = Path(tmp) / "two channels.wav"
        stereo(example, source)
        for lag in (-17, 0, 17):
            command = [binary, source, "--start-cue", "90", "--end-cue", "0",
                       "--lag-samples", str(lag), "--copy-cues", "--channel", "1",
                       "--audio", "clip.wav", "--max-hz", "1000", "--band-audio", "band.wav",
                       "--aligned-audio", "aligned.wav", "--force", "--quiet"]
            subprocess.run(command, cwd=tmp, check=True, timeout=20)
            for name in ("clip.wav", "band.wav"):
                total += probe(ffprobe, Path(tmp) / name, wanted, 4096, 1)
            start, length = max(-lag, 0), 4096 - abs(lag)
            selected = [(cue, i - start) for cue, i in wanted if start <= i <= start + length]
            total += probe(ffprobe, Path(tmp) / "aligned.wav", selected, length, 2)
        alignment = example.parent / "alignment.wav"
        for mode, positions in (("errors", [230, 742, 1234, 1766, 2262, 2790]),
                                ("error-peaks", [233, 745, 1257, 1769, 2281, 2793])):
            subprocess.run([binary, alignment, "--channel", "2", "--reference", alignment,
                            "--reference-channel", "1", "--error-limit", "0.2", "--error-gap", "40",
                            "--embed-cues", mode, "--audio", "primary.wav", "--pair-audio", "pair.wav",
                            "--difference-audio", "difference.wav", "--force", "--quiet"],
                           cwd=tmp, check=True, timeout=20)
            wanted = list(enumerate(positions, 1))
            for name, channels, codec in (("primary.wav", 1, "pcm_s32le"), ("pair.wav", 2, "pcm_f64le"),
                                          ("difference.wav", 1, "pcm_f64le")):
                total += probe(ffprobe, Path(tmp) / name, wanted, 3072, channels, 16000, codec)
    print(f"FFprobe verified {total} numeric cues and exact sample durations in 15 PCM32 and float64 WAVs.")


if __name__ == "__main__":
    main()
