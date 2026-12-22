"""A wall-time measurement of complete CLI invocations, including file I/O."""
import argparse
import math
from pathlib import Path
import platform
import statistics
import struct
import subprocess
import tempfile
import time
import wave


RATE = 48000
DURATION = 60
REPEATS = 5


def fixture(path):
    # Two distinct channels with exact 1 s periodicity. Reuse the same block
    # to exclude source synthesis from the timed region.
    block = bytearray()
    for i in range(RATE):
        t = math.tau * i / RATE
        left = 0.53 * math.sin(750 * t) + 0.27 * math.sin(1840 * t)
        right = 0.34 * math.cos(2300 * t) + 0.14 * math.sin(317 * t)
        block += struct.pack("<hh", round(32768 * left), round(32768 * right))
    with wave.open(str(path), "wb") as file:
        file.setnchannels(2)
        file.setsampwidth(2)
        file.setframerate(RATE)
        for _ in range(DURATION):
            file.writeframesraw(block)


def measure_dense(binary, folder, csv_only=False):
    """Alternate encodings on the same selection and include all file I/O."""
    source = Path(__file__).resolve().parents[1] / "examples" / "calls.wav"
    frames, bins = 1 + (20000 - 1024) // 80, 513
    rows = frames * bins
    common = [str(binary), str(source), "--end-s", "1.25", "--fft", "1024", "--hop", "80",
              "--quiet", "--force"]
    cases = [("CSV", "--spectrum", folder / "bins.csv", 0)]
    if not csv_only:
        cases.extend([("amplitude NPY", "--matrix", folder / "bins.npy", 8),
                      ("complex NPY", "--complex-matrix", folder / "phase.npy", 16)])
    readings = {label: [] for label, _, _, _ in cases}
    for trial in range(8):
        start_at = trial % len(cases)
        for label, flag, target, _ in cases[start_at:] + cases[:start_at]:
            start = time.perf_counter()
            subprocess.run([*common, flag, str(target)], check=True)
            readings[label].append(time.perf_counter() - start)
    for label, _, target, size in cases:
        if size:
            assert target.stat().st_size == 128 + size * rows
        else:
            with target.open("rb") as file:
                assert sum(1 for _ in file) == rows + 1
        values = readings[label][1:]
        median = statistics.median(values)
        print(f"Spectrum {label} | {frames} x {bins} = {rows:,} values | {target.stat().st_size:,} bytes | "
              f"median {median * 1000:.3f} ms over 7 trials | {rows / median:,.0f} values/s | "
              f"range {min(values) * 1000:.3f} to {max(values) * 1000:.3f} ms")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", nargs="?", type=Path, default=Path("sweepglass"))
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--csv-only", action="store_true")
    group.add_argument("--matrix-only", action="store_true")
    args = parser.parse_args()
    binary = args.command.resolve()
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        measure_dense(binary, root, args.csv_only)
        if args.csv_only or args.matrix_only:
            return
        source = root / "tones.wav"
        fixture(source)
        version = subprocess.check_output([str(binary), "--version"], text=True).strip()
        print(f"{version}, {platform.system()} {platform.machine()}, {DURATION}s stereo PCM16, "
              f"{RATE} Hz, FFT 2048, hop 512, 5 peaks, -90 dBFS")
        peaks = ["--peaks", "tones.csv", "--top", "5"]
        for label, extra in [("peaks", peaks), ("peaks + PNG", [*peaks, "--png", "tones.png"]),
                             ("reassigned PNG + peaks", [*peaks, "--png", "tones.png",
                                                         "--reassign-image", "--reassign"]),
                             ("peaks + phase", [*peaks, "--phase"]),
                             ("Welch PSD", ["--psd", "power.csv"]),
                             ("flux + onsets", ["--flux", "flux.csv", "--onsets", "onsets.csv"]),
                             ("harmonics", ["--harmonics", "harmonics.csv", "--fundamental-hz", "750"]),
                             ("stereo delay", ["--delay", "delay.csv"]),
                             ("aligned copy", ["--aligned-audio", "aligned.wav", "--lag-samples", "-13"]),
                             ("channel stats", ["--channel-stats", "levels.csv"]),
                             ("band audio", ["--band-audio", "band.wav", "--min-hz", "300",
                                             "--max-hz", "1200"])]:
            cmd = [str(binary), str(source), "--fft", "2048", "--hop", "512",
                   "--floor-db", "-90", "--quiet", "--force", *extra]
            durations = []
            for trial in range(REPEATS + 1):
                start = time.perf_counter()
                subprocess.run(cmd, check=True, cwd=root)
                elapsed = time.perf_counter() - start
                if trial:
                    durations.append(elapsed)
            median = statistics.median(durations)
            if "--peaks" in extra:
                assert (root / "tones.csv").stat().st_size > 1000
            if "--png" in extra:
                assert (root / "tones.png").stat().st_size > 1000
            if "--band-audio" in extra:
                with wave.open(str(root / "band.wav"), "rb") as clip:
                    assert clip.getnframes() == RATE * DURATION and clip.getnchannels() == 1
                    assert clip.getsampwidth() == 4 and clip.getframerate() == RATE
            if "--aligned-audio" in extra:
                with wave.open(str(root / "aligned.wav"), "rb") as clip:
                    assert clip.getnframes() == RATE * DURATION - 13 and clip.getnchannels() == 2
                    assert clip.getsampwidth() == 4 and clip.getframerate() == RATE
            if "--reassign" in extra:
                with (root / "tones.csv").open("rb") as file:
                    assert file.readline().endswith(b",reassigned_hz\n")
                assert b"Reassigned" in (root / "tones.png").read_bytes()
            if "--phase" in extra:
                with (root / "tones.csv").open("rb") as file:
                    assert file.readline().endswith(b",phase_rad,instant_hz\n")
            delay_rows = 1 + (RATE * DURATION - 2048) // 512
            for flag, lines in (("--psd", 1026), ("--channel-stats", 3), ("--delay", delay_rows + 1),
                                ("--flux", delay_rows + 1), ("--harmonics", 5 * delay_rows + 1)):
                if flag in extra:
                    with (root / extra[extra.index(flag) + 1]).open("rb") as file:
                        assert sum(1 for _ in file) == lines
            print(f"{label}: {[round(t, 4) for t in durations]} s | median {median:.4f} s | "
                  f"{DURATION / median:.1f}x real time")


if __name__ == "__main__":
    main()
