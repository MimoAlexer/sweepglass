"""Direct DFT, spectral subtraction and overlap-add without an FFT library."""

import cmath
import csv
import math
from pathlib import Path
import random
import struct
import subprocess
import sys
import tempfile
import unittest
import wave


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
RATE = 8192
HEADER = "bin,frequency_hz,mean_power,rms,rms_dbfs".split(",")


def oracle(noise, target, m, n, hop, bins, reduction, factor, gain):
    """Analyze only complete reference windows, synthesize all overlapping windows."""
    w = [math.sin(math.pi * j / m) ** 2 for j in range(m)]
    norm = math.fsum(v * v for v in w)
    roots = [cmath.exp(-1j * math.tau * i / n) for i in range(n)]
    roots[::n // 4] = [1, -1j, -1, 1j]

    def forward(x, start):
        weighted = [x[start + j] * v if 0 <= start + j < len(x) else 0
                    for j, v in enumerate(w)]
        result = {}
        for k in bins:
            terms = [v * roots[(k * j) % n] for j, v in enumerate(weighted)]
            result[k] = complex(math.fsum(t.real for t in terms), math.fsum(t.imag for t in terms))
        return result

    starts = range(0, len(noise) - m + 1, hop)
    spectra = [forward(noise, start) for start in starts]
    background = {k: math.fsum(abs(s[k]) ** 2 for s in spectra) / len(spectra) for k in bins}
    profile = {k: background[k] * (1 if k in (0, n // 2) else 2) / (n * norm) for k in bins}
    mean_energy = math.fsum((noise[start + j] * v) ** 2 for start in starts
                           for j, v in enumerate(w)) / (len(starts) * norm)

    output = [0.0] * len(target)
    weights = [0.0] * len(target)
    minimum_power = 10 ** (-reduction / 10)
    # Index over all integer hop multiples whose support intersects the clip.
    for block in range(1 - math.ceil(m / hop), math.ceil(len(target) / hop)):
        start = block * hop
        coefficients = [0j] * n
        for k, z in forward(target, start).items():
            power = abs(z) ** 2
            if power:
                retained = max(minimum_power * power, power - factor * background[k])
                coefficients[k] = z * math.sqrt(retained / power)
                if k not in (0, n // 2):
                    coefficients[n - k] = coefficients[k].conjugate()
        for j, v in enumerate(w):
            i = start + j
            if 0 <= i < len(target):
                inverse = math.fsum((z * roots[(-j * k) % n]).real
                                    for k, z in enumerate(coefficients)) / n
                output[i] += inverse * v
                weights[i] += v * v
    scale = 2**31 * 10 ** (gain / 20)
    return [scale * a / b for a, b in zip(output, weights)], profile, mean_energy


def quantize(x):
    integer = math.floor(abs(x) + .5)
    return max(-2**31, min(2**31 - 1, integer if x >= 0 else -integer))


def samples(seed, length, limit=22000):
    rng = random.Random(seed)
    return [rng.randint(-limit, limit) for _ in range(length)]


class NoiseTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="sweepglass subtraction ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / "signal and noise.wav"

    def run_cli(self, *options):
        cmd = [BINARY, self.source, "--quiet", "--force", *self.grid, *options]
        proc = subprocess.run(list(map(str, cmd)), cwd=self.root, capture_output=True, timeout=20)
        self.assertEqual(proc.returncode, 0, f"{proc.args!r}\n{proc.stderr!r}")

    def check(self, left, noise, target, *, m=16, n=16, hop=5, band=None, gain=0,
              reduction=None, factor=None, right=None, channel="mix"):
        if right is None:
            raw = left
            values = left
        else:
            self.assertEqual(len(left), len(right))
            raw = [s for pair in zip(left, right) for s in pair]
            if channel == 2:
                values = right
            else:
                sign = -1 if channel == "side" else 1
                values = [(a + sign * b) / 2 for a, b in zip(left, right)]
        with wave.open(str(self.source), "wb") as file:
            file.setparams((1 if right is None else 2, 2, RATE, len(left), "NONE", "not compressed"))
            file.writeframes(struct.pack(f"<{len(raw)}h", *raw))
        x = [s / 32768 for s in values]
        a, b = noise
        start, stop = target
        self.grid = ["--window", m, "--fft", n, "--hop", hop, "--channel", channel,
                     "--start-sample", start, "--end-sample", stop, "--band-gain-db", gain]
        if band is not None:
            self.grid += ["--min-hz", band[0] * RATE / n, "--max-hz", band[1] * RATE / n]
        bins = range(band[0], band[1] + 1) if band else range(n // 2 + 1)
        controls = ["--noise-range", f"{a}:{b}"]
        if reduction is not None:
            controls += ["--reduction-db", reduction]
        if factor is not None:
            controls += ["--noise-factor", factor]
        expected, profile, energy = oracle(x[a:b], x[start:stop], m, n, hop, bins,
                                           18 if reduction is None else reduction,
                                           1 if factor is None else factor, gain)
        ordinary = self.root / "plain.wav"
        only = self.root / "without csv.wav"
        combined = self.root / "combined.wav"
        table = self.root / "noise.csv"
        self.run_cli("--band-audio", ordinary, "--features", "original.csv")
        self.run_cli("--band-audio", only, *controls)
        self.run_cli("--band-audio", combined, *controls, "--noise-profile", table,
                     "--features", "with noise.csv")
        self.assertEqual((self.root / "original.csv").read_bytes(),
                         (self.root / "with noise.csv").read_bytes())
        self.assertEqual(only.read_bytes(), combined.read_bytes())
        if reduction == 0 or factor == 0 or energy == 0:
            self.assertEqual(combined.read_bytes(), ordinary.read_bytes())

        with wave.open(str(combined), "rb") as file:
            self.assertEqual(file.getparams()[:4], (1, 4, RATE, stop - start))
            actual = struct.unpack(f"<{stop - start}i", file.readframes(stop - start))
        for i, (observed, ideal) in enumerate(zip(actual, expected)):
            if observed != quantize(ideal):
                # Independent forward/inverse summation can straddle a half-code.
                self.assertLessEqual(abs(observed - ideal), .50005, (i, observed, ideal))

        with table.open(newline="", encoding="ascii") as file:
            reader = csv.DictReader(file)
            self.assertEqual(reader.fieldnames, HEADER)
            rows = list(reader)
        self.assertEqual([int(row["bin"]) for row in rows], list(bins))
        for row, k in zip(rows, bins):
            power = profile[k]
            self.assertEqual(float(row["frequency_hz"]), k * RATE / n)
            for field, desired in (("mean_power", power), ("rms", math.sqrt(power)),
                                   ("rms_dbfs", 10 * math.log10(power) if power else -math.inf)):
                self.assertTrue(math.isclose(float(row[field]), desired, rel_tol=2e-10,
                                             abs_tol=2e-14), (k, field, row[field], desired))
        if band is None:
            self.assertAlmostEqual(math.fsum(float(r["mean_power"]) for r in rows),
                                   energy, delta=1e-13)
        return actual, table.read_bytes()

    def test_default_full_band_and_ignored_reference_tail(self):
        x = samples(9388, 201)
        x[9:66] = samples(4201, 57, 8500)
        baseline = self.check(x, (9, 66), (85, 162))
        # Last complete window [49,65). The next window would need sample 69.
        x[8], x[65], x[66], x[84], x[162] = 32767, -32768, 32000, -31000, 30000
        self.assertEqual(self.check(x, (9, 66), (85, 162)), baseline)

    def test_stereo_post_target_noise_and_padded_narrow_band(self):
        left = samples(95, 224)
        right = samples(432, 224)
        left[123:199] = samples(43, 76, 4200)
        right[123:199] = samples(954, 76, 8100)
        for channel in ("mix", "side", 2):
            with self.subTest(channel=channel):
                self.check(left, (123, 199), (7, 91), right=right, channel=channel,
                           m=32, n=64, hop=11, band=(3, 14), gain=-3.25,
                           factor=1.6, reduction=6.75)

    def test_nonintegral_fft_ratio_with_noise_and_overlap_synthesis(self):
        x = samples(200, 191)
        for m, n, hop in ((18, 32, 7), (30, 64, 13), (50, 64, 25)):
            with self.subTest(m=m):
                self.check(x, (5, 80), (83, 187), m=m, n=n, hop=hop,
                           band=(1, 15), gain=-4.25, factor=.95, reduction=15)

    def test_dc_nyquist_and_very_short_clips(self):
        x = samples(201, 121)
        x[37:91] = samples(932, 54, 2900)
        for length, band in ((1, (0, 0)), (3, (16, 16)), (5, (6, 6)),
                             (6, (0, 4)), (11, (12, 16)), (13, None)):
            with self.subTest(length=length, band=band):
                self.check(x, (37, 91), (5, 5 + length), n=32, hop=7,
                           band=band, reduction=23.5, factor=.73)

    def test_impulse_reference_forces_exact_attenuation_floor(self):
        # The center impulse has magnitude nearly one in every bin.
        # Every signal DFT magnitude is bounded by 8 * 1500 / 32768.
        target = samples(123, 73, 1500)
        x = [0] * 8 + [32767] + [0] * 7 + target
        codes, _ = self.check(x, (0, 16), (16, len(x)), n=64, hop=5,
                              reduction=12, gain=-2.5)
        scale = 10 ** (-14.5 / 20)
        self.assertEqual(codes, tuple(quantize((s << 16) * scale) for s in target))

    def test_single_sample_with_partial_subtraction(self):
        # The one target sample is at the Hann peak of the preceding frame.
        # Its power is four times the centered reference impulse at every bin.
        x = [0] * 8 + [8192] + [0] * 7 + [16384]
        codes, _ = self.check(x, (0, 16), (16, 17), hop=8, n=32, factor=1.5)
        self.assertEqual(codes, (quantize((1 << 30) * math.sqrt(1 - 1.5 / 4)),))

    def test_unity_paths_and_silent_target(self):
        x = samples(321, 142)
        x[90:133] = [0] * 43
        for bounds, reduction, factor, band in (((3, 41), 0, 1, (1, 7)),
                                              ((3, 41), 20, 0, None),
                                              ((90, 133), 24, 1.5, None)):
            with self.subTest(noise=bounds, reduction=reduction, factor=factor):
                self.check(x, bounds, (45, 87), reduction=reduction, factor=factor,
                           band=band, hop=8)
        actual, _ = self.check(x, (3, 41), (90, 133), n=32)
        self.assertEqual(actual, (0,) * 43)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
