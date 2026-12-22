"""Measure Sweepglass spectral subtraction against a known clean chirp.

Run python3 tools/noise_sweep.py ./sweepglass with Python 3.9 or later.
The first 24,000 samples supply the reference and the next 24,000 are
reconstructed. The final three cases share exactly the same measured audio.
Only the reference changes, so differences isolate the cost of a bad match.

SNR uses the complete output, with no time alignment, gain fitting or edge
trimming. It penalizes both remaining background and damage to the chirp.
SNR changes are descriptive. Only format, length and bypass are enforced.
"""

import argparse
import csv
import math
from pathlib import Path
import random
import struct
import subprocess
import sys
import tempfile
import wave


RATE = 16000
SAMPLES = 24000
FFT = 512
HOP = 128
SEED = 1729
FACTORS = (0, 1, 2, 4)


def pcm(value):
    return round(value * (1 << 31))


def chirp(i):
    """Linear 800 to 1200 Hz sweep with 25 ms fades at each end."""
    t = i / RATE
    phase = math.tau * t * (800 + 200 * i / SAMPLES)
    ramp = min(i, SAMPLES - 1 - i, RATE // 40) / (RATE // 40)
    return pcm(0.20 * math.sin(phase) * math.sin(math.pi * ramp / 2) ** 2)


def fixtures(clean):
    rng = random.Random(SEED)

    def broadband():
        return [pcm(0.18 * (2 * rng.random() - 1)) for _ in clean]

    def mixture(background):
        return [s + b for s, b in zip(clean, background)]

    # Different draws from the same distribution in the two halves.
    yield "Broadband", broadband(), mixture(broadband())

    # The 1.5 s prefix contains whole periods of both hum components.
    phase = [math.tau * i / RATE for i in range(SAMPLES)]
    hum = [pcm(0.135 * math.sin(120 * t) + 0.052 * math.sin(240 * t)) for t in phase]
    target = mixture(hum)
    yield "Matched hum", hum, target
    # A stale 1 kHz whine overlaps the desired sweep and misses the hum.
    whine = [pcm(math.hypot(0.135, 0.052) * math.sin(1000 * t)) for t in phase]
    yield "Changed tone", whine, target
    # Simulate accidentally learning from a passage containing the source.
    yield "Chirp in reference", target, target


def write_source(path, prefix, target):
    samples = prefix + target
    with wave.open(str(path), "wb") as stream:
        stream.setparams((1, 4, RATE, len(samples), "NONE", "not compressed"))
        stream.writeframes(struct.pack(f"<{len(samples)}i", *samples))


def read_output(path):
    with wave.open(str(path), "rb") as stream:
        actual = (stream.getnchannels(), stream.getsampwidth(), stream.getframerate(),
                  stream.getnframes(), stream.getcomptype())
        if actual != (1, 4, RATE, SAMPLES, "NONE"):
            raise RuntimeError(f"Expected {SAMPLES} mono PCM32 samples at {RATE} Hz, got {actual}")
        data = stream.readframes(SAMPLES)
    if len(data) != 4 * SAMPLES:
        raise RuntimeError("Truncated PCM32 audio")
    return struct.unpack(f"<{SAMPLES}i", data)


def snr(clean, observed):
    # Python integers retain the full sum of squares for PCM32 input.
    signal = sum(x * x for x in clean)
    error = sum((y - x) ** 2 for x, y in zip(clean, observed))
    return 10 * math.log10(signal / error) if error else math.inf


def measure(binary, root, reduction):
    clean = [chirp(i) for i in range(SAMPLES)]
    for index, (case, prefix, target) in enumerate(fixtures(clean)):
        source = root / f"input-{index}.wav"
        write_source(source, prefix, target)
        baseline = snr(clean, target)
        for factor in FACTORS:
            output = root / f"output-{index}-{factor}.wav"
            args = [binary, source, "--fft", FFT, "--window", FFT, "--hop", HOP,
                    "--noise-range", f"0:{len(prefix)}", "--start-sample", len(prefix),
                    "--noise-factor", factor, "--reduction-db", reduction,
                    "--band-audio", output, "--quiet"]
            subprocess.run(list(map(str, args)), check=True, timeout=15)
            result = read_output(output)
            if (factor == 0 or reduction == 0) and result != tuple(target):
                raise RuntimeError(f"{case} with factor {factor} failed the PCM32 bypass check")
            yield case, factor, baseline, snr(clean, result)


def report(rows, reduction):
    print(f"SNR in dB against the clean chirp. Higher is better. Reduction limit {reduction:g} dB.")
    print(f"{RATE} Hz, {SAMPLES} samples per half, FFT/window {FFT}, hop {HOP}, seed {SEED}.")
    print(f"{'Reference case':<20} {'Input':>8}" + "".join(f"{'F=' + str(f):>8}" for f in FACTORS))
    for case in dict.fromkeys(row[0] for row in rows):
        scores = [row for row in rows if row[0] == case]
        print(f"{case:<20} {scores[0][2]:8.2f}" + "".join(f"{row[3]:8.2f}" for row in scores))
    print("F is the noise factor. Every F=0 output matched its input sample for sample.")
    print("The last three rows use the same chirp plus hum with different reference audio.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", type=Path, help="path to the Sweepglass executable")
    parser.add_argument("--reduction-db", type=float, default=18, help="attenuation limit in dB [18]")
    parser.add_argument("--csv", action="store_true", help="emit a row for each reconstruction")
    args = parser.parse_args()
    if not 0 <= args.reduction_db <= 120:
        parser.error("--reduction-db must be in [0, 120]")
    with tempfile.TemporaryDirectory(prefix="sweepglass noise sweep ") as directory:
        rows = list(measure(args.command.resolve(), Path(directory), args.reduction_db))
    if args.csv:
        writer = csv.writer(sys.stdout, lineterminator="\n")
        writer.writerow(["case", "noise_factor", "reduction_db", "samples",
                         "input_snr_db", "output_snr_db", "change_db"])
        for case, factor, before, after in rows:
            writer.writerow([case, factor, args.reduction_db, SAMPLES,
                             f"{before:.6f}", f"{after:.6f}", f"{after - before:.6f}"])
    else:
        report(rows, args.reduction_db)


if __name__ == "__main__":
    main()
