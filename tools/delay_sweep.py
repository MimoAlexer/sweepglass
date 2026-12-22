"""Measure --delay on fixed-seed stereo frames, with no external audio or packages.

Each broadband frame is a different excerpt. Right delayed by d samples
means R[i] = sign * source[i-d] before noise. Source history and future
come from a longer random sequence, so there is no circular join or silent
padding. Independent noise in each channel has the specified AC SNR before
PCM32 rounding. The clean and noisy runs reuse the same draws.

Accuracy is descriptive. Only CLI structure and agreement with direct
integer arithmetic are pass/fail checks, including for noisy trials.
"""

import argparse
import csv
import math
from pathlib import Path
import random
import statistics
import struct
import subprocess
import sys
import tempfile
import time
import wave


RATE = 48000
SEED = 20261123
TRIALS = 48
SHIFTS = (-12, -7, -3, 3, 7, 12)
SNRS = (6, 0, -6, -12)
CASES = ("clean", *(f"{db:+d}dB" for db in SNRS), "near-rail", "period16", "unrelated", "half+0dB")
COLUMNS = ("window", "max_lag", "case", "trials", "in_range", "exact_lag", "exact_with_polarity",
           "mean_abs_error_samples", "median_abs_correlation", "margin_p10", "margin_median",
           "margin_p90", "correct_modulo_period")


def ac_energy(values):
    avg = sum(values) / len(values)
    return math.fsum((x - avg)**2 for x in values)


def synthesize(size, trial):
    """Yield each condition for one trial. Vary the sign independently of delay."""
    rng = random.Random(SEED + 97 * size + trial)
    lag = SHIFTS[trial % len(SHIFTS)]
    sign = 1 if (trial // len(SHIFTS)) % 2 == 0 else -1
    half = size // 2
    source = [2 * rng.random() - 1 for _ in range(2 * size)]
    noise_l = [2 * rng.random() - 1 for _ in range(size)]
    noise_r = [2 * rng.random() - 1 for _ in range(size)]
    left = source[half:half + size]
    right = source[half - lag:half - lag + size]
    offset, scale = 1 << 30, 1 << 22
    left_gain = math.sqrt(ac_energy(left) / ac_energy(noise_l))
    right_gain = math.sqrt(ac_energy(right) / ac_energy(noise_r))

    def noisy(data, noise, gain, polarity):
        return [polarity * offset + round(scale * (x + gain * y)) for x, y in zip(data, noise)]

    a = [offset + round(scale * x) for x in left]
    b = [-offset + sign * round(scale * x) for x in right]
    yield "clean", lag, sign, a, b
    for snr in SNRS:
        gain = 10 ** (-snr / 20)
        a = noisy(left, noise_l, left_gain * gain, 1)
        b = noisy([sign * x for x in right], noise_r, right_gain * gain, -1)
        yield f"{snr:+d}dB", lag, sign, a, b

    # Five integer levels close to either signed PCM32 endpoint.
    a = [(1 << 31) - 3 + round(2 * x) for x in left]
    b = [-(1 << 31) + 2 + sign * round(2 * x) for x in right]
    yield "near-rail", lag, sign, a, b

    # An infinite repeating signal has equivalent delays modulo its period.
    motif = [round(scale * x) for x in left[:16]]
    a = motif * (size // 16)
    b = [sign * motif[(i - lag) % 16] for i in range(size)]
    yield "period16", lag, sign, a, b

    a = [offset + round(scale * x) for x in left]
    b = [-offset + round(scale * x) for x in noise_r]
    yield "unrelated", None, None, a, b

    # At the extreme search limit only half of the frame overlaps.
    lag = half if lag > 0 else -half
    right = source[half - lag:half - lag + size]
    gain = math.sqrt(ac_energy(right) / ac_energy(noise_r))
    a = noisy(left, noise_l, left_gain, 1)
    b = noisy([sign * x for x in right], noise_r, gain, -1)
    yield "half+0dB", lag, sign, a, b


def recording(path, size):
    """Batch trials into a single WAV with one independent frame per trial."""
    groups = {name: [] for name in CASES}
    for i in range(TRIALS):
        for key, lag, sign, a, b in synthesize(size, i):
            data = struct.pack(f"<{2 * size}i", *(v for pair in zip(a, b) for v in pair))
            groups[key].append((lag, sign, data))
    truth = []
    with wave.open(str(path), "wb") as file:
        file.setparams((2, 4, RATE, TRIALS * len(CASES) * size, "NONE", "not compressed"))
        for key, trials in groups.items():
            for lag, sign, data in trials:
                file.writeframesraw(data)
                # Exhaustive direct verification on all short windows.
                truth.append((key, lag, sign, data if size == 64 else None))
    return truth


def direct(data, limit):
    """Integer-centered, noncircular correlation including all competing lags."""
    left, right = zip(*struct.iter_unpack("<ii", data))
    n = len(left)
    sl, sr = sum(left), sum(right)
    x = [n * a - sl for a in left]
    y = [n * b - sr for b in right]
    norm2 = sum(a*a for a in x) * sum(b*b for b in y)
    dots = {}
    for lag in range(-limit, limit + 1):
        pairs = zip(x[max(0, -lag):], y[max(0, lag):])
        dots[lag] = sum(a * b for a, b in pairs)
    best = max(map(abs, dots.values()))
    ties = [k for k, v in dots.items() if (best - abs(v))**2 * 10**24 <= norm2]
    winner = min(ties, key=lambda k: (abs(k), k))
    score = dots.pop(winner)
    norm = math.sqrt(norm2)
    return winner, score / norm, max(map(abs, dots.values())) / norm


def run(binary, source, size, limit, truth):
    table = source.with_suffix(".csv")
    args = [binary, source, "--fft", size, "--hop", size, "--max-lag", limit,
            "--end-sample", len(truth) * size, "--delay", table, "--quiet", "--force"]
    start = time.perf_counter()
    subprocess.run(list(map(str, args)), check=True, timeout=15)
    elapsed = time.perf_counter() - start
    with table.open(encoding="ascii", newline="") as stream:
        rows = list(csv.DictReader(stream))
    if len(rows) != len(truth):
        raise RuntimeError(f"Expected {len(truth)} windows, received {len(rows)}")
    groups = {}
    errors = []
    for j, (row, (name, lag, sign, data)) in enumerate(zip(rows, truth)):
        pos = tuple(int(row[k]) for k in ("frame", "start_sample", "valid_samples", "max_lag"))
        if pos != (j, j * size, size, limit):
            raise RuntimeError(f"Unexpected frame grid {pos}")
        got = int(row["lag_samples"])
        score, runner = float(row["correlation"]), float(row["runner_up_abs"])
        if not (-limit <= got <= limit and abs(score) <= 1 and 0 <= runner <= abs(score) + 2e-12):
            raise RuntimeError(f"Invalid delay result {row}")
        if data:
            k, best, other = direct(data, limit)
            err = max(abs(best - score), abs(runner - other))
            if got != k or err > 1e-10:
                raise RuntimeError(f"Direct check failed for {name} frame {j}, lag {got} vs {k}, error {err}")
            errors.append(err)
        groups.setdefault(name, []).append((lag, sign, got, score, abs(score) - runner))
    return groups, errors, elapsed


def summarize(size, limit, name, trials):
    margins = [t[4] for t in trials]
    quantiles = statistics.quantiles(margins, n=10, method="inclusive")
    magnitude = statistics.median(abs(t[3]) for t in trials)
    interval = correct = joint = mae = modulo = None
    if name != "unrelated":
        interval = sum(abs(lag) <= limit for lag, *_ in trials)
        correct = sum(lag == got for lag, _, got, _, _ in trials)
        joint = sum(lag == got and score * sign > 0 for lag, sign, got, score, _ in trials)
        mae = statistics.mean(abs(lag - got) for lag, _, got, _, _ in trials)
    if name == "period16":
        modulo = sum((lag - got) % 16 == 0 for lag, _, got, _, _ in trials)
    return (size, limit, name, len(trials), interval, correct, joint, mae, magnitude,
            quantiles[0], statistics.median(margins), quantiles[-1], modulo)


def report(results, errors, elapsed):
    print(f"Seed {SEED}, {TRIALS} trials per row, shifts {SHIFTS}, half inverted.")
    print("SNR is per channel. half+0dB uses +/- half a window. All true lags exceed limit 2.")
    print("Hits require exact sample lag. Joint also requires polarity. A dash means no unique truth.")
    print("Margin = |correlation| - runner_up_abs. Last column counts correct period aliases.")
    print("Window  Limit  Case        Hits Joint    MAE  med|r|  gap10  gap50  gap90 mod16")
    for size, limit, name, _, _, hit, joint, mae, mag, lo, mid, hi, mod in results:
        def cell(value):
            return "-" if value is None else str(value)
        error = "-" if mae is None else f"{mae:.2f}"
        print(f"{size:6} {limit:6}  {name:10} {cell(hit):>4} {cell(joint):>5} {error:>6} "
              f"{mag:7.4f} {lo:6.4f} {mid:6.4f} {hi:6.4f} {cell(mod):>5}")
    print(f"{len(errors)} direct integer checks passed, max score difference {max(errors):.3g}.")
    print(f"CLI wall time {elapsed:.3f} s, including WAV reads and CSV writes.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", type=Path, help="path to the Sweepglass executable")
    parser.add_argument("--csv", action="store_true", help="emit deterministic summary rows on stdout")
    args = parser.parse_args()
    binary = args.command.resolve()
    results, errors, elapsed = [], [], 0.0
    with tempfile.TemporaryDirectory(prefix="sweepglass delay sweep ") as temp:
        source = Path(temp) / "trials.wav"
        for size in (64, 512, 4096):
            truth = recording(source, size)
            # Deliberate miss, matched search, then the full allowed range.
            for limit, tested in [(2, truth[:TRIALS]), (12, truth[:-TRIALS]), (size // 2, truth)]:
                groups, checks, seconds = run(binary, source, size, limit, tested)
                elapsed += seconds
                errors.extend(checks)
                for key, trials in groups.items():
                    results.append(summarize(size, limit, key, trials))
    if args.csv:
        writer = csv.writer(sys.stdout, lineterminator="\n")
        writer.writerow(COLUMNS)
        writer.writerows(results)
    else:
        report(results, errors, elapsed)


if __name__ == "__main__":
    main()
