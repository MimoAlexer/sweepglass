"""MFCC checks from direct Hann projections, mirror DFT and inverse DCT."""

import csv
import math
from pathlib import Path
import random
import subprocess
import sys
import tempfile
import unittest

if __package__:
    from .test_loudness_oracle import wav
    from .test_mel_oracle import filters, projected
else:
    from test_loudness_oracle import wav
    from test_mel_oracle import filters, projected


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"


def mirror_projection(values):
    # The even extension occupies the odd grid points of a 4B-periodic
    # sequence. Its real Fourier coordinates give twice the cosine sums.
    n = len(values)
    mirrored = values + values[::-1]
    cosines = [math.cos(math.tau * j / (4*n)) for j in range(4*n)]
    result = []
    for k in range(n):
        s = math.fsum(x * cosines[(k * (2*j+1)) % (4*n)] for j, x in enumerate(mirrored))
        result.append(s * math.sqrt((2 if k else 1) / n) / 2)
    return result


def reconstruct(coefficients):
    n = len(coefficients)
    dc = coefficients[0] / math.sqrt(n)
    return [dc + math.sqrt(2/n) * math.fsum(
        c * math.cos(math.pi * k * (j+.5) / n)
        for k, c in enumerate(coefficients[1:], 1)) for j in range(n)]


def table(path, count):
    with path.open(encoding="ascii", newline="") as f:
        rows = list(csv.reader(f))
    header = ["frame", "start_sample", "time_s"] + [f"c{i}" for i in range(count)]
    if rows[0] != header:
        raise AssertionError((rows[0], header))
    return rows[1:]


class MfccOracleTests(unittest.TestCase):
    def check(self, values, m, n, hop, *, rate=11003, start=31,
              bands=None, count=None, floor=None, first=0, last=None):
        temp = tempfile.TemporaryDirectory(prefix="sweepglass mfcc ")
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        source = root / "source.wav"
        selected = [.875] * start + values + [-.75] * 39
        source.write_bytes(wav([selected, [-x for x in selected]], rate, True))
        base = [BINARY, source, "--allow-float", "--quiet", "--channel", "side",
                "--start-sample", start, "--end-sample", start + len(values),
                "--window", m, "--fft", n, "--hop", hop]
        last = n // 2 if last is None else last
        if first:
            base += ["--min-hz", (first-.25) * rate / n]
        if last < n // 2:
            base += ["--max-hz", (last+.25) * rate / n]

        def run(*flags):
            cmd = list(map(str, [*base, *flags]))
            proc = subprocess.run(cmd, cwd=root, capture_output=True, timeout=15)
            self.assertEqual(proc.returncode, 0, f"{cmd!r}\n{proc.stderr!r}")

        b = 40 if bands is None else bands
        c = min(b, 13) if count is None else count
        db = -100. if floor is None else floor
        requested = []
        if bands is not None:
            requested += ["--mel-bands", bands]
        if count is not None:
            requested += ["--mfcc-count", count]
        if floor is not None:
            requested += ["--mfcc-floor-db", floor]
        run("--mfcc", "requested.csv", *requested)
        run("--mel", "independent.csv", "--mel-bands", b)
        run("--mfcc", "full.csv", "--mfcc-count", b, "--mfcc-floor-db", db,
            "--mel", "joint.csv", "--mel-bands", b, "--floor-db", -3,
            "--png", "small.png", "--display-floor-db", -200,
            "--max-width", 2, "--max-height", 3)
        self.assertEqual((root / "joint.csv").read_bytes(), (root / "independent.csv").read_bytes())
        trunc, full = table(root / "requested.csv", c), table(root / "full.csv", b)
        offsets = range(0, max(1, len(values)-m+1), hop)
        self.assertEqual(len(trunc), len(offsets))
        self.assertEqual(len(full), len(offsets))
        bank = [taps for _, _, _, taps in filters(rate, n, first, last, b)]
        minimum = db * math.log(10) / 10
        results = []
        for index, offset in enumerate(offsets):
            row = full[index]
            self.assertEqual(len(row), b + 3)
            self.assertEqual(row[:3+c], trunc[index])
            self.assertEqual(row[:2], [str(index), str(start + offset)])
            self.assertAlmostEqual(float(row[2]), (start + offset + m/2)/rate, delta=1e-11)
            power = projected(values[offset:offset+m], m, n)
            mel = [math.fsum(w * power[k] for k, w in taps) for taps in bank]
            logs = [max(minimum, math.log(p)) if p else minimum for p in mel]
            coeff = list(map(float, row[3:]))
            for k, (observed, ideal) in enumerate(zip(coeff, mirror_projection(logs))):
                self.assertAlmostEqual(observed, ideal, delta=1e-9, msg=(index, k))
            for j, (observed, ideal) in enumerate(zip(reconstruct(coeff), logs)):
                self.assertAlmostEqual(observed, ideal, delta=1e-9, msg=(index, j))
            self.assertTrue(math.isclose(math.fsum(x*x for x in coeff),
                                         math.fsum(x*x for x in logs),
                                         rel_tol=1e-11, abs_tol=1e-15))
            if not any(mel):
                self.assertTrue(math.isfinite(coeff[0]))
                self.assertEqual(coeff[1:], [0.] * (b - 1))
            results.append(coeff)
        return results

    def test_default_count_and_cropped_padded_grid(self):
        rng = random.Random(168)
        x = [rng.uniform(-.8, .8) for _ in range(137)]
        self.check(x, 64, 128, 17)
        self.check(x, 32, 128, 11, first=5, last=53, bands=19,
                   count=7, floor=-79.25, rate=44101, start=53)
        self.check(x[:13], 32, 128, 5, bands=9, floor=-240)

    def test_undersampled_bank_and_floor_shifts(self):
        impulse = [0.] * 8 + [.25] + [0.] * 7
        detailed, = self.check(impulse, 16, 16, 7, bands=256, floor=-120.75)
        self.assertTrue(any(abs(x) > 1. for x in detailed[1:]))
        high, = self.check(impulse, 16, 16, 7, bands=256, floor=0.)
        self.assertEqual(high, [0.] * 256)
        self.check(impulse, 16, 16, 8, first=4, last=5, bands=6, count=1)

    def test_silent_frames_and_one_filter(self):
        for floor in (-240, -63.125, 0):
            with self.subTest(floor=floor):
                frames = self.check([0.] * 69, 32, 64, 11, bands=5, floor=floor)
                for coefficients in frames:
                    self.assertAlmostEqual(coefficients[0], math.sqrt(5) * floor * math.log(10) / 10,
                                           delta=1e-11)
        self.check([0., .125, -.25, .75], 16, 32, 8, bands=1, count=1)

    def test_unfloored_gain_changes_only_dc_coefficient(self):
        x = [0.] * 32 + [.5] + [0.] * 31
        original, = self.check(x, 64, 128, 13, bands=10, floor=-180)
        scaled, = self.check([v/4 for v in x], 64, 128, 13, bands=10, floor=-180)
        self.assertAlmostEqual(scaled[0] - original[0], math.sqrt(10)*math.log(1/16), delta=1e-10)
        for a, b in zip(original[1:], scaled[1:]):
            self.assertAlmostEqual(a, b, delta=1e-10)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
