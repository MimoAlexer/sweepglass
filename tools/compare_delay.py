"""Compare full --delay runs from two local builds, including CSV fidelity.

Run from the extracted project with a prior executable and the new executable.
No source files or recordings outside the generated fixture are read.
"""
import argparse
import csv
import math
from pathlib import Path
import random
import resource
import statistics
import struct
import subprocess
import tempfile
import time
import wave


def fixture(path):
    """Thirty seconds of identical input for each build, independent L/R noise."""
    rate = 48000
    rng = random.Random(1988)
    x = [rng.randrange(-18000, 18001) for _ in range(rate)]
    audio = bytearray()
    for i, value in enumerate(x):
        y = -x[i - 19] // 2 + rng.randrange(-6000, 6001)
        audio.extend(struct.pack("<hh", 3000 + value, y - 500))
    with wave.open(str(path), "wb") as stream:
        stream.setparams((2, 2, rate, 0, "NONE", "not compressed"))
        for _ in range(30):
            stream.writeframesraw(audio)


def cpu():
    usage = resource.getrusage(resource.RUSAGE_CHILDREN)
    return usage.ru_utime + usage.ru_stime


def measure(binary, root, name, size):
    command = [binary, "stereo.wav", "--fft", str(size), "--hop", str(size // 4),
               "--delay", name, "--quiet", "--force"]
    start_cpu, start_time = cpu(), time.perf_counter()
    subprocess.run(command, cwd=root, check=True, timeout=90)
    return time.perf_counter() - start_time, cpu() - start_cpu


def check(root, size):
    def rows(name):
        with (root / name).open(newline="") as stream:
            return list(csv.DictReader(stream))
    before, after = rows("before.csv"), rows("after.csv")
    count = 1 + (30 * 48000 - size) // (size // 4)
    if len(before) != count or len(after) != count:
        raise ValueError("missing frames")
    worst = 0.0
    for a, b in zip(before, after):
        for key in ("correlation", "runner_up_abs"):
            left, right = float(a.pop(key)), float(b.pop(key))
            if not math.isclose(left, right, abs_tol=1e-12, rel_tol=0):
                raise ValueError(f"{key} differs at {a['frame']}")
            worst = max(worst, abs(left - right))
        if a != b or int(b["lag_samples"]) != 19:
            raise ValueError(f"unexpected timing or delay {a}, {b}")
    return count, worst


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("before", type=Path)
    parser.add_argument("after", type=Path)
    opts = parser.parse_args()
    binaries = (opts.before.resolve(), opts.after.resolve())
    print(" vs ".join(subprocess.check_output([b, "--version"], text=True).strip() for b in binaries))
    print("30 s stereo PCM16, 48 kHz, 75% overlap, +/-64 samples. Six alternating trials after warm-up.")
    with tempfile.TemporaryDirectory(prefix="delay comparison ") as folder:
        root = Path(folder)
        fixture(root / "stereo.wav")
        for size in (2048, 65536):
            results = [[], []]
            for trial in range(7):
                for index in ([0, 1] if trial % 2 else [1, 0]):
                    elapsed = measure(binaries[index], root, ("before.csv", "after.csv")[index], size)
                    if trial:
                        results[index].append(elapsed)
            count, error = check(root, size)
            print(f"{size} samples, {count} matching lags, largest score difference {error:.3g}")
            for field, name in enumerate(("wall", "CPU")):
                a, b = [statistics.median(pair[field] for pair in series) for series in results]
                print(f"  {name:<4} median {a:.4f} -> {b:.4f} s ({a/b:.3f}x)")


if __name__ == "__main__":
    main()
