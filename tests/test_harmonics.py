"""Compare joint harmonic fits with direct, uncentered real-matrix QR."""

import csv
from functools import lru_cache
import math
from pathlib import Path
import random
import subprocess
import sys
import tempfile
import unittest
import wave


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
HEADER = ("frame,start_sample,time_s,valid_samples,fundamental_hz,harmonic,frequency_hz,"
          "amplitude,dbfs,relative_db,dc_offset,residual_rms,thd,thd_db").split(",")


def dot(a, b):
    return math.fsum(x * y for x, y in zip(a, b))


@lru_cache(maxsize=16)
def design(size, rate, fundamental, count):
    """Modified Gram-Schmidt QR with a second pass for orthogonality."""
    columns = [[1.0] * size]
    for order in range(1, count + 1):
        arguments = [math.tau * fundamental * order * i / rate for i in range(size)]
        columns.extend([[fn(t) for t in arguments] for fn in (math.cos, math.sin)])
    q = []
    r = [[0.0] * len(columns) for _ in columns]
    for j, col in enumerate(columns):
        v = col[:]
        for _ in range(2):
            for i, u in enumerate(q):
                a = dot(u, v)
                r[i][j] += a
                v = [x - a * y for x, y in zip(v, u)]
        r[j][j] = math.sqrt(dot(v, v))
        q.append([x / r[j][j] for x in v])
    return columns, q, r


def fit(samples, rate, fundamental, count):
    columns, q, r = design(len(samples), rate, fundamental, count)
    coeff = [0.0] * len(columns)
    for i in reversed(range(len(coeff))):
        coeff[i] = (dot(q[i], samples) - dot(r[i][i + 1:], coeff[i + 1:])) / r[i][i]
    residual = [x - dot(row, coeff) for x, row in zip(samples, zip(*columns))]
    amplitudes = [math.hypot(a, b) for a, b in zip(coeff[1::2], coeff[2::2])]
    return amplitudes, coeff[0], math.sqrt(dot(residual, residual) / len(samples))


def signal(length, rate, fundamental, levels, dc):
    # Known phases, independent of the recovery basis and of window alignment.
    return [dc + math.fsum(a * math.sin(math.tau * h * fundamental * i / rate + 0.39 * h * h)
                           for h, a in enumerate(levels, 1)) for i in range(length)]


class HarmonicTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="sweepglass harmonics ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def db(self, actual, linear):
        if linear == 0:
            self.assertEqual(float(actual), -math.inf)
        else:
            self.assertAlmostEqual(float(actual), 20 * math.log10(linear), delta=1e-8)

    def check(self, samples, fundamental, *, rate=8192, count=None, m=128, n=512, hop=37,
              start=0, end=None, bits=16, channels=None, options=()):
        # Samples are specified in integer PCM code units. A selected signal
        # may include half counts from stereo mid or side.
        if channels is None:
            channels = [samples]
        end = len(samples) if end is None else end
        source, output = self.root / "fixture.wav", self.root / "fit.csv"
        with wave.open(str(source), "wb") as file:
            file.setparams((len(channels), bits // 8, rate, len(samples), "NONE", "not compressed"))
            file.writeframes(b"".join(v.to_bytes(bits // 8, "little", signed=True)
                                      for group in zip(*channels) for v in group))
        cmd = [BINARY, source, "--quiet", "--force", "--fft", n, "--window", m, "--hop", hop,
               "--start-sample", start, "--end-sample", end, "--fundamental-hz", fundamental,
               "--harmonics", output, *options]
        if count is not None:
            cmd.extend(["--harmonic-count", count])
        else:
            count = 5
        proc = subprocess.run(list(map(str, cmd)), cwd=self.root, timeout=30, capture_output=True)
        self.assertEqual(proc.returncode, 0, f"{proc.args!r}\n{proc.stderr!r}")
        with output.open(encoding="ascii", newline="") as stream:
            reader = csv.DictReader(stream)
            self.assertEqual(reader.fieldnames, HEADER)
            rows = list(reader)
        starts = range(start, max(start + 1, end - m + 1), hop)
        self.assertEqual(len(rows), len(starts) * count)
        scale = 1 << (bits - 1)
        for frame, first in enumerate(starts):
            y = [x / scale for x in samples[first:min(first + m, end)]]
            batch = rows[frame * count:(frame + 1) * count]
            for h, row in enumerate(batch, 1):
                self.assertEqual(tuple(int(row[k]) for k in ("frame", "start_sample", "valid_samples", "harmonic")),
                                 (frame, first, len(y), h))
                self.assertAlmostEqual(float(row["time_s"]), (first + m / 2) / rate, delta=1e-12)
                self.assertEqual(float(row["fundamental_hz"]), fundamental)
                self.assertAlmostEqual(float(row["frequency_hz"]), fundamental * h, delta=1e-10)
            if len(y) < m:
                for row in batch:
                    self.assertEqual([row[k] for k in HEADER[7:]], [""] * 7)
                continue
            expected, dc, residual = fit(y, rate, fundamental, count)
            actual = [float(row["amplitude"]) for row in batch]
            for row, got, want in zip(batch, actual, expected):
                self.assertGreaterEqual(got, 0)
                self.assertAlmostEqual(got, want, delta=2e-12)
                self.assertAlmostEqual(float(row["dc_offset"]), dc, delta=2e-12)
                self.assertAlmostEqual(float(row["residual_rms"]), residual, delta=2e-12)
                # A numerical null can have a tiny nonzero amplitude, so
                # verify logarithms from the measured values at those bins.
                self.db(row["dbfs"], got)
                if expected[0] < 1e-9:
                    self.assertEqual([row[k] for k in ("relative_db", "thd", "thd_db")], [""] * 3)
                else:
                    self.db(row["relative_db"], got / actual[0])
                    thd = float(row["thd"])
                    reference = math.hypot(*expected[1:]) / expected[0]
                    self.assertTrue(math.isclose(thd, reference, rel_tol=1e-9, abs_tol=2e-11),
                                    (thd, reference))
                    self.db(row["thd_db"], thd)
        return rows

    def test_off_grid_default_count_known_tones_and_dc(self):
        rate, f, dc = 8000, 437.375, -0.111
        levels = [.55, .055, .025, .008, .003]
        clean = signal(321, rate, f, levels, dc)
        # Self-check the reference on an exact, unquantized model.
        fitted, offset, error = fit(clean[13:141], rate, f, len(levels))
        for got, want in zip(fitted, levels):
            self.assertAlmostEqual(got, want, delta=1e-13)
        self.assertAlmostEqual(offset, dc, delta=1e-13)
        self.assertLess(error, 1e-13)
        x = [round(v * (1 << 31)) for v in clean]
        args = dict(rate=rate, bits=32, start=13, end=307)
        rows = self.check(x, f, **args)
        self.assertEqual(rows, self.check(x, f, count=5, n=128, **args))
        for i, row in enumerate(rows):
            self.assertAlmostEqual(float(row["amplitude"]), levels[i % 5], delta=3e-10)
            self.assertLess(float(row["residual_rms"]), 3e-10)
            self.assertAlmostEqual(float(row["thd"]), math.hypot(*levels[1:]) / levels[0], delta=1e-9)

    def test_noise_dc_and_component_outside_the_model(self):
        rng = random.Random(521)
        rate, f = 44100, 867.12345
        x = signal(347, rate, f, [.22, .17, .04, .001, .03, .02], .32)
        x = [round((v + rng.uniform(-.016, .016) + .05 * math.cos(.517 * j)) * (1 << 23))
             for j, v in enumerate(x)]
        rows = self.check(x, f, rate=rate, bits=24, hop=29, count=6, start=11, end=335)
        self.assertTrue(all(float(row["residual_rms"]) > .01 for row in rows))

    def test_inclusive_frequency_limits_with_sixteen_orders(self):
        # 2*8192/128 = 128. At F=252, order 16 lies one window bin below Nyquist.
        rng = random.Random(110)
        x = [rng.randrange(-31111, 31111) for _ in range(347)]
        for f in (128, 252):
            with self.subTest(fundamental=f):
                self.check(x, f, count=16, hop=71, start=7, end=310)

    def test_first_sample_impulse_is_unweighted(self):
        # A Hann analysis would erase this impulse. The orthogonal fit has
        # one DC column and six sinusoidal columns of known lengths.
        rows = self.check([24576] + [0] * 31, 1024, count=3, m=32, n=64, hop=9)
        for row in rows:
            self.assertAlmostEqual(float(row["dc_offset"]), .75 / 32, delta=1e-14)
            self.assertAlmostEqual(float(row["amplitude"]), 1.5 / 32, delta=1e-14)
            self.assertAlmostEqual(float(row["residual_rms"]), .75 * math.sqrt(25) / 32, delta=1e-14)
            self.assertAlmostEqual(float(row["thd"]), math.sqrt(2), delta=1e-12)

    def test_selected_pair_and_crop_ignore_spectral_limits(self):
        rng = random.Random(370)
        data = [[rng.randrange(-20000, 20000) for _ in range(280)] for _ in range(3)]
        selected = [(z - x) / 2 for x, z in zip(data[0], data[2])]
        settings = ("--pair", "3,1", "--channel", "side")
        params = dict(channels=data, start=17, end=272, hop=43, count=4)
        original = self.check(selected, 618.25, options=settings, **params)
        combo = (*settings, "--max-hz", 0, "--spectrum", "dc.csv")
        self.assertEqual(original, self.check(selected, 618.25, options=combo, **params))
        self.check(data[1], 618.25, options=("--channel", 2), **params)

    def test_silence_dc_only_and_absent_fundamental(self):
        x = [0] * 128 + [23000] * 128 + [0, 14000, 0, -14000] * 32
        rows = self.check(x, 1024, hop=128, count=3)
        self.assertTrue(all(r["thd_db"] == "" for r in rows))
        self.assertTrue(all(float(r["dbfs"]) == -math.inf for r in rows[:3]))
        self.assertAlmostEqual(float(rows[7]["amplitude"]), 14000 / 32768, delta=1e-13)

    def test_tiny_pcm32_fundamental_below_and_above_ratio_gate(self):
        # Integer sample codes at 1/8 and 1/4 of the sample rate. Both
        # windows have a second harmonic, but only one resolves ratios.
        frames = [[round(a * math.cos(math.tau * i / 8)) + [0, 2, 0, -2][i % 4]
                   for i in range(128)] for a in (1, 4)]
        rows = self.check(frames[0] + frames[1], 1024, hop=128, bits=32, count=2)
        self.assertLess(float(rows[0]["amplitude"]), 1e-9)
        self.assertGreater(float(rows[2]["amplitude"]), 1e-9)
        self.assertEqual([bool(r["thd"]) for r in rows], [False, False, True, True])

    def test_partial_first_window_and_incomplete_last_hop(self):
        x = [8192, 12000, -7100, 2331, -2100, 0, 670, 13000] * 30
        for length in (1, 127, 128, 160):
            with self.subTest(length=length):
                rows = self.check(x, 285, count=2, start=13, end=13 + length, hop=37)
                self.assertEqual(len(rows), 2)
                self.assertEqual(bool(rows[0]["amplitude"]), length >= 128)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
