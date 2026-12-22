#!/usr/bin/env python3
"""Optional, offline FFmpeg/Sweepglass RIFF and RF64 interoperability check.

    python3 tools/rf64_interop.py ./sweepglass

This check invokes a local FFmpeg. All input samples are synthesized here.
"""

import argparse
import csv
import io
import json
import math
from pathlib import Path
import struct
import shutil
import subprocess
import tempfile
import zlib


SIZE, HOP = 128, 31
# Bits, channels, sample rate, number of hops after the first full window.
# Odd u8 and s24 byte counts exercise FFmpeg's RF64 padding convention.
CASES = [(8, 1, 8000, 1), (8, 3, 11025, 3), (8, 2, 16000, 4),
         (16, 1, 22050, 0), (16, 2, 44100, 5), (16, 4, 48000, 6),
         (24, 1, 48000, 3), (24, 3, 44100, 7), (24, 2, 96000, 8),
         (32, 1, 32000, 2), (32, 2, 44100, 9), (32, 6, 96000, 4)]

FLOAT_CASES = [(width, channels, rate, hops) for width in (32, 64)
               for channels, rate, hops in [(1, 16000, 3), (2, 44100, 5), (6, 48000, 7)]]


def check(condition, detail):
    if not condition:
        raise ValueError(detail)


def run(folder, *command):
    proc = subprocess.run(list(map(str, command)), cwd=folder, capture_output=True,
                          text=True, timeout=30, env={"LC_ALL": "C", "TMPDIR": str(folder)})
    check(proc.returncode == 0, f"{proc.args!r} returned {proc.returncode}: {proc.stderr.strip()}")
    return proc.stdout


def synthesize(bits, channels, count):
    scale = 1 << (bits - 1)
    tones = [(5 + 8 * c, .375 + c / 16) for c in range(channels)]
    samples = [tuple(round(scale * a * math.cos(math.tau * k * (j % SIZE) / SIZE + .37))
                     for k, a in tones) for j in range(count)]
    if bits == 8:
        raw = bytes(x + 128 for frame in samples for x in frame)
    else:
        raw = b"".join(x.to_bytes(bits // 8, "little", signed=True) for frame in samples for x in frame)
    return tones, samples, raw


def verify_container(path, kind, raw, count):
    """Check the generated file, independently of Sweepglass's WAV decoder."""
    data = path.read_bytes()
    tag, length, form = struct.unpack_from("<4sI4s", data)
    check(tag == kind.encode() and form == b"WAVE", f"{path.name}: incorrect container")
    rf64 = kind == "RF64"
    check(length == (0xffffffff if rf64 else len(data) - 8), "wrong RIFF length")
    offset = 12
    if rf64:
        marker, size, riff_size, payload, sample_count = struct.unpack_from("<4sIQQQ", data, offset)
        check(marker == b"ds64" and size >= 28, "RF64 must start with ds64")
        check(riff_size == len(data) - 8 and sample_count == count, "incorrect ds64 sizes")
        offset += 8 + size + size % 2
    while offset + 8 <= len(data):
        tag, size = struct.unpack_from("<4sI", data, offset)
        offset += 8
        if tag == b"data":
            if rf64:
                check(size == 0xffffffff, "missing RF64 data size sentinel")
                size = payload
            # Some FFmpeg releases include the zero pad in ds64.dataSize.
            # The sample count and the original interleaved bytes disambiguate it.
            padded = rf64 and len(raw) % 2 and size == len(raw) + 1
            check(size == len(raw) or padded, "unexpected data length")
            check(data[offset:offset + len(raw)] == raw, "FFmpeg changed the PCM samples")
            if padded:
                check(data[offset + len(raw):offset + size] == b"\0", "nonzero RF64 padding")
            return bool(padded)
        offset += size + size % 2
    raise ValueError("missing PCM data")


def png_raster(data, frames):
    """Compare PNG image data independently of ancillary text or compression."""
    check(data[:8] == b"\x89PNG\r\n\x1a\n", "bad PNG signature")
    offset, compressed, header = 8, bytearray(), None
    while offset < len(data):
        length, tag = struct.unpack_from(">I4s", data, offset)
        end = offset + 8 + length
        check(zlib.crc32(data[offset + 4:end]) == struct.unpack_from(">I", data, end)[0],
              "incorrect PNG CRC")
        payload = data[offset + 8:end]
        if tag == b"IHDR":
            header = struct.unpack(">IIBBBBB", payload)
        elif tag == b"IDAT":
            compressed.extend(payload)
        offset = end + 4
    check(header == (frames, SIZE // 2 + 1, 8, 2, 0, 0, 0), "unexpected PNG dimensions or format")
    raster = zlib.decompress(compressed)
    check(len(raster) == (frames * 3 + 1) * (SIZE // 2 + 1), "truncated PNG scanlines")
    return raster


def analyze(binary, folder, kind, rate, bits, channels, count, view, floating):
    args = [binary, kind + ".wav", "--fft", SIZE, "--hop", HOP, "--channel", view]
    if floating:
        args.append("--allow-float")
    info = json.loads(run(folder, *args, "--inspect"))
    expected = {"container": kind, "sample_rate_hz": rate, "bits_per_sample": bits,
                "channels": channels, "samples_per_channel": count}
    if floating:
        expected["encoding"] = "ieee_float"
    for key, value in expected.items():
        check(info["input"].get(key) == value, f"{kind}: wrong {key} in --inspect: {info['input']}")
    outputs = {name: f"{kind}-{view}-{name}.csv" for name in ("peaks", "spectrum", "features")}
    outputs["png"] = f"{kind}-{view}.png"
    outputs["audio"] = f"{kind}-{view}.wav"
    outputs["float-audio"] = f"{kind}-{view}-precise.wav"
    files = [arg for name, path in outputs.items() for arg in ("--" + name, path)]
    run(folder, *args, "--floor-db", -36, "--top", channels, *files)
    result = {name: (folder / path).read_bytes() for name, path in outputs.items()}
    result["png"] = png_raster(result["png"], 1 + (count - SIZE) // HOP)
    return result


def direct_amplitude(frame, k):
    """One-sided sinusoidal amplitude via direct, non-FFT quadrature."""
    v = [s * math.sin(math.pi * j / SIZE)**2 for j, s in enumerate(frame)]
    w = math.tau * k / SIZE
    real = math.fsum(x * math.cos(w * j) for j, x in enumerate(v))
    imag = math.fsum(x * math.sin(w * j) for j, x in enumerate(v))
    return 4 * math.hypot(real, imag) / SIZE


def check_tables(tables, samples, tones, view, bits, rate):
    def read(key):
        return list(csv.DictReader(io.StringIO(tables[key].decode("utf-8"))))

    scale = 1 << (bits - 1)
    if view == "mix":
        values = [sum(pair) / (scale * len(tones)) for pair in samples]
        expected = {k: level / len(tones) for k, level in tones}
    else:
        values = [pair[view - 1] / scale for pair in samples]
        k, level = tones[view - 1]
        expected = {k: level}
    starts = range(0, len(values) - SIZE + 1, HOP)
    peaks, bins, features = read("peaks"), read("spectrum"), read("features")
    check(len(peaks) == len(starts) * len(expected), "wrong peak count")
    check(len(bins) == len(starts) * (SIZE // 2 + 1), "wrong spectrum length")
    check(len(features) == len(starts), "wrong feature count")
    worst = 0.0
    for j, start in enumerate(starts):
        frame = values[start:start + SIZE]
        feature = features[j]
        rms = math.sqrt(math.fsum(x * x for x in frame) / SIZE)
        check(int(feature["start_sample"]) == start and abs(float(feature["rms"]) - rms) < 1e-11,
              "feature time or RMS mismatch")
        current = {int(row["bin"]): row for row in peaks if int(row["frame"]) == j}
        check(set(current) == set(expected), f"frame {j}: expected bins {list(expected)}, got {list(current)}")
        for k, level in expected.items():
            row = bins[j * (SIZE // 2 + 1) + k]
            measured = float(row["amplitude"])
            check(int(row["bin"]) == k and float(row["frequency_hz"]) == k * rate / SIZE,
                  "incorrect spectrum bin or frequency")
            check(float(current[k]["amplitude"]) == measured, "peak and spectrum disagree")
            check(abs(measured - level) <= 1 / scale + 1e-12, "tone error exceeds one PCM count")
            worst = max(worst, abs(measured - direct_amplitude(frame, k)))
    check(worst < 1e-11, f"independent DFT amplitude error {worst}")
    return len(peaks), worst


def check_audio(ffmpeg, folder, samples, bits, view):
    """Re-read a native mono export with an independent offline PCM decoder."""
    target = f"decoded-{view}.pcm"
    run(folder, ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error",
        "-protocol_whitelist", "file", "-i", f"RIFF-{view}.wav", "-map", "0:a:0",
        "-c:a", "pcm_s32le", "-f", "s32le", target)
    decoded = (folder / target).read_bytes()
    check(len(decoded) == 4 * len(samples), "wrong decoded PCM32 length")
    for i, (word,) in enumerate(struct.iter_unpack("<i", decoded)):
        values = samples[i] if view == "mix" else [samples[i][view - 1]]
        scaled = sum(values) << (32 - bits)
        whole, residue = divmod(abs(scaled), len(values))
        rounded = whole + (2 * residue >= len(values))
        expected = -rounded if scaled < 0 else rounded
        check(word == expected, f"channel {view}, sample {i}: PCM32 mismatch")


def check_float_audio(ffmpeg, folder, samples, bits, view):
    """Decode the emitted IEEE WAV via FFmpeg and compare every double."""
    target = f"precise-{view}.f64"
    run(folder, ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error",
        "-protocol_whitelist", "file", "-i", f"RIFF-{view}-precise.wav", "-map", "0:a:0",
        "-c:a", "pcm_f64le", "-f", "f64le", target)
    scale = 1 << (bits - 1)
    values = ((sum(frame) / (scale * len(frame))) if view == "mix" else (frame[view - 1] / scale)
              for frame in samples)
    expected = b"".join(struct.pack("<d", value) for value in values)
    check((folder / target).read_bytes() == expected, f"channel {view}: binary64 mismatch")


def check_pair(binary, ffmpeg, folder, samples, bits, floating):
    """Decode a reordered, shifted, inverted pair from both containers."""
    count = len(samples)
    channels = len(samples[0])
    expected = b"".join(struct.pack("<ii", samples[i][-1] << (32 - bits),
                                    (-samples[i + 5][0]) << (32 - bits))
                        for i in range(3, count - 7))
    for kind in ("RIFF", "RF64"):
        output = kind + "-pair.wav"
        flags = ["--allow-float"] if floating else []
        run(folder, binary, kind + ".wav", *flags, "--pair", f"{channels},1", "--lag-samples", 5,
            "--invert-right", "--start-sample", 3, "--end-sample", count - 2, "--aligned-audio", output)
        target = kind + "-pair.pcm"
        run(folder, ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error",
            "-protocol_whitelist", "file", "-i", output, "-map", "0:a:0",
            "-c:a", "pcm_s32le", "-f", "s32le", target)
        check((folder / target).read_bytes() == expected,
              f"{kind} channel pair {channels},1 alignment differs from the source integers")


def exercise(binary, ffmpeg, folder, width, channels, rate, hops, floating):
    count = SIZE + hops * HOP
    # Dyadic inputs let us compare PCM32 words exactly after a float round trip.
    bits = (24 if width == 32 else 32) if floating else width
    tones, samples, raw = synthesize(bits, channels, count)
    if floating:
        packed = "<f" if width == 32 else "<d"
        scale = 1 << (bits - 1)
        raw = b"".join(struct.pack(packed, x / scale) for frame in samples for x in frame)
        fmt = f"f{width}le"
    else:
        fmt = "u8" if bits == 8 else f"s{bits}le"
    (folder / "signal.pcm").write_bytes(raw)
    for kind, mode in [("RIFF", "never"), ("RF64", "always")]:
        run(folder, ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error",
            "-protocol_whitelist", "file", "-f", fmt, "-ar", rate, "-ac", channels,
            "-i", "signal.pcm", "-map", "0:a:0", "-c:a", "copy", "-rf64", mode,
            "-f", "wav", kind + ".wav")
        padded = verify_container(folder / (kind + ".wav"), kind, raw, count)
    matches, worst = 0, 0.0
    views = list(range(1, channels + 1)) + ["mix"]
    for view in views:
        riff, rf64 = [analyze(binary, folder, kind, rate, width, channels, count, view, floating)
                      for kind in ("RIFF", "RF64")]
        for name, data in riff.items():
            check(data == rf64[name], f"{name} differs between containers for channel {view}")
        check_audio(ffmpeg, folder, samples, bits, view)
        check_float_audio(ffmpeg, folder, samples, bits, view)
        n, err = check_tables(riff, samples, tones, view, bits, rate)
        matches += n
        worst = max(worst, err)
    if channels >= 2:
        check_pair(binary, ffmpeg, folder, samples, bits, floating)
    return len(views), matches, worst, padded


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sweepglass", type=Path, help="path to the compiled executable")
    parser.add_argument("--ffmpeg", type=Path, default=Path(shutil.which("ffmpeg") or "ffmpeg"),
                        help="path to the local FFmpeg executable")
    parser.add_argument("--float", dest="floating", action="store_true",
                        help="exercise normalized IEEE binary32 and binary64 inputs")
    args = parser.parse_args()
    cases = FLOAT_CASES if args.floating else CASES
    binary, ffmpeg = args.sweepglass.resolve(), args.ffmpeg.resolve()
    for path in (binary, ffmpeg):
        if not path.is_file():
            parser.error(f"executable not found: {path}")
    total_views = total_matches = padded = 0
    worst = 0.0
    for case in cases:
        with tempfile.TemporaryDirectory(prefix="rf64-check-", dir=Path(__file__).resolve().parent) as tmp:
            try:
                views, matches, error, includes_pad = exercise(binary, ffmpeg, Path(tmp), *case, args.floating)
            except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
                raise SystemExit(f"Failed (bits, channels, rate, hops) {case}: {exc}") from exc
        total_views += views
        total_matches += matches
        padded += includes_pad
        worst = max(worst, error)
    print(f"Passed {len(cases)} RIFF/RF64 pairs, {total_views} channel views, "
          f"{total_matches} peak measurements. Maximum DFT amplitude error {worst:.3g}.")
    aligned = 2 * sum(channels >= 2 for _, channels, _, _ in cases)
    print(f"Re-decoded {total_views} mono and {aligned} aligned stereo PCM32 exports sample by sample.")
    print(f"Re-decoded {total_views} mono IEEE binary64 exports byte for byte.")
    print(f"RF64 files counting odd data padding in ds64.dataSize: {padded}")


if __name__ == "__main__":
    main()
