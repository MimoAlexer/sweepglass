"""Independent direct-quadrature checks of stereo Welch coherence and phase."""

import math
from pathlib import Path
import random
import subprocess
import sys
import tempfile
import unittest

if __package__:
    from .test_cli import fmt, pcm, read_csv, wav
else:
    from test_cli import fmt, pcm, read_csv, wav


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
HEADER = ("bin,frequency_hz,frames,left_psd_per_hz,right_psd_per_hz,cross_real_per_hz,"
          "cross_imag_per_hz,coherence,phase_deg").split(",")
EPS = 256 * sys.float_info.epsilon


def quadrature(values, size):
    """Project a real, already windowed frame onto the positive-frequency basis."""
    result = []
    for k in range(size // 2 + 1):
        angles = [math.tau * ((k * j) % size) / size for j in range(len(values))]
        real = math.fsum(x * math.cos(a) for x, a in zip(values, angles))
        imag = (0.0 if k in (0, size // 2) else
                -math.fsum(x * math.sin(a) for x, a in zip(values, angles)))
        result.append(complex(real, imag))
    return result


def reference(left, right, size, hop, rate):
    """Compute all bins, even for a cropped band, and an independent time integral."""
    window = [math.sin(math.pi * j / size)**2 for j in range(size)]
    energy = math.fsum(x * x for x in window)
    gain = math.fsum(window)
    copies = [1] + [2] * (size // 2 - 1) + [1]
    frames = []
    integrals = []
    for start in range(0, max(1, len(left) - size + 1), hop):
        # Omitting trailing zeros in the dot products leaves both gains intact.
        a = [x * w for x, w in zip(left[start:start + size], window)]
        b = [x * w for x, w in zip(right[start:start + size], window)]
        integrals.append(math.fsum(x * y for x, y in zip(a, b)) / energy)
        frames.append((quadrature(a, size), quadrature(b, size)))
    count = len(frames)

    def resolved(side):
        powers = [[(abs(z) * c / gain)**2 for z, c in zip(frame[side], copies)]
                  for frame in frames]
        cutoff = EPS**2 * math.fsum(max(row) for row in powers)
        return [math.fsum(column) > cutoff for column in zip(*powers)]

    left_ok, right_ok = resolved(0), resolved(1)
    result = []
    for k, c in enumerate(copies):
        factor = c / (rate * energy * count)
        a = factor * math.fsum(abs(x[k])**2 for x, _ in frames)
        b = factor * math.fsum(abs(y[k])**2 for _, y in frames)
        products = [x[k].conjugate() * y[k] for x, y in frames]
        re = factor * math.fsum(p.real for p in products)
        im = factor * math.fsum(p.imag for p in products)
        coherence = phase = None
        if left_ok[k] and right_ok[k]:
            if count >= 2:
                coherence = (re * re + im * im) / (a * b)
            if math.hypot(re, im) > EPS * math.sqrt(a * b):
                phase = math.degrees(math.atan2(im, re))
        result.append((a, b, re, im, coherence, phase))
    return count, result, math.fsum(integrals) / count


class CoherenceTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="sweepglass coherence ")
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.source = self.root / "pair.wav"

    def invoke(self, *args):
        command = [BINARY, self.source, "--quiet", *args]
        result = subprocess.run(list(map(str, command)), cwd=self.root, timeout=20,
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, f"{result.args!r}\n{result.stderr}")

    def tables(self, options, channel):
        with tempfile.TemporaryDirectory(dir=self.root) as tmp:
            folder = Path(tmp)
            target = folder / "stereo coherence.csv"
            self.invoke("--coherence", target, "--channel", channel, *options)
            initial = target.read_bytes()
            fields, rows = read_csv(target)
            self.assertEqual(fields, HEADER)
            for side, key in ((1, "left_psd_per_hz"), (2, "right_psd_per_hz")):
                psd = folder / f"channel{side}.csv"
                self.invoke("--channel", side, "--coherence", target, "--psd", psd,
                            "--force", *options)
                self.assertEqual(target.read_bytes(), initial)
                powers = read_csv(psd)[1]
                self.assertEqual([r["bin"] for r in rows], [r["bin"] for r in powers])
                for row, power in zip(rows, powers):
                    self.assertTrue(math.isclose(float(row[key]), float(power["psd_per_hz"]),
                                                 rel_tol=1e-10, abs_tol=1e-30), (row, power))
            return rows

    def compare(self, left, right, *, bits=16, rate=8000, size=32, hop=32, channel="mix",
                start=0, end=None, first=0, last=None):
        self.assertEqual(len(left), len(right))
        end = len(left) if end is None else end
        last = size // 2 if last is None else last
        raw = (s for pair in zip(left, right) for s in pair)
        self.source.write_bytes(wav(fmt(bits, 2, rate), pcm(raw, bits)))
        width = rate / size
        options = ["--fft", size, "--hop", hop, "--start-sample", start, "--end-sample", end]
        if first or last != size // 2:
            options.extend(["--min-hz", first * width, "--max-hz", last * width])
        rows = self.tables(options, channel)
        scale = 1 << (bits - 1)
        count, expected, integral = reference([x / scale for x in left[start:end]],
                                              [x / scale for x in right[start:end]],
                                              size, hop, rate)
        bins = range(first, last + 1)
        self.assertEqual([int(r["bin"]) for r in rows], list(bins))
        peak_a = max(row[0] for row in expected)
        peak_b = max(row[1] for row in expected)
        cross_tol = 3e-14 * math.sqrt(peak_a * peak_b)
        tolerances = (1e-25 * peak_a, 1e-25 * peak_b, cross_tol, cross_tol)
        for k, row in zip(bins, rows):
            with self.subTest(bin=k):
                self.assertEqual(int(row["frames"]), count)
                self.assertEqual(float(row["frequency_hz"]), k * width)
                for key, value, tol in zip(HEADER[3:7], expected[k], tolerances):
                    self.assertTrue(math.isclose(float(row[key]), value,
                                                 rel_tol=1e-9, abs_tol=tol), (key, value, row))
                coherence, phase = expected[k][4:]
                if coherence is None:
                    self.assertEqual(row["coherence"], "")
                else:
                    observed = float(row["coherence"])
                    self.assertTrue(0 <= observed <= 1, row)
                    self.assertAlmostEqual(observed, coherence, delta=2e-9)
                if phase is None:
                    self.assertEqual(row["phase_deg"], "")
                else:
                    observed = float(row["phase_deg"])
                    self.assertTrue(-180 <= observed <= 180, row)
                    self.assertAlmostEqual(math.remainder(observed - phase, 360), 0, delta=1e-6)
        if first == 0 and last == size // 2:
            actual = width * math.fsum(float(r["cross_real_per_hz"]) for r in rows)
            self.assertAlmostEqual(actual, integral, delta=2e-14)
        return rows

    def test_random_overlaps_crops_and_absolute_bin_numbers(self):
        rng = random.Random(629)
        left, right = [[rng.randrange(-8388608, 8388608) for _ in range(249)] for _ in range(2)]
        # Fifteen complete windows and seven leftover samples.
        args = dict(rate=44100, bits=24, start=13, end=206, hop=11)
        full = self.compare(left, right, **args)
        self.assertTrue(all(r["frames"] == "15" for r in full))
        self.assertTrue(any(0.01 < float(r["coherence"]) < 0.95 for r in full))
        cropped = self.compare(left, right, first=4, last=11, channel="side", **args)
        self.assertEqual(cropped, full[4:12])
        self.assertEqual(self.compare(left, right, first=8, last=8, **args), full[8:9])

    def test_lag_lead_and_inversion(self):
        left = [16384, 0, -16384, 0] * 39
        for cycle, expected in [([0, 8192, 0, -8192], -90), ([0, -8192, 0, 8192], 90),
                                ([-8192, 0, 8192, 0], 180), ([8192, 0, -8192, 0], 0)]:
            with self.subTest(phase=expected):
                rows = self.compare(left, cycle * 39, hop=9)
                self.assertAlmostEqual(float(rows[8]["coherence"]), 1, delta=1e-13)
                self.assertAlmostEqual(float(rows[8]["phase_deg"]), expected, delta=1e-9)
                # A band with only transform roundoff stays unresolved even
                # when the strong bins are outside the requested export.
                self.assertEqual(self.compare(left, cycle * 39, hop=9, first=2, last=4),
                                 rows[2:5])

    def test_dc_and_nyquist_are_not_doubled(self):
        left = [48, 16] * 64
        right = [0, -32] * 64
        rows = self.compare(left, right, bits=8, rate=8192)
        for k, shoulder, phase in [(0, 1, 180), (16, 15, 0)]:
            self.assertEqual(float(rows[k]["phase_deg"]), phase)
            self.assertEqual(float(rows[k]["cross_imag_per_hz"]), 0)
            for key in ("left_psd_per_hz", "right_psd_per_hz", "cross_real_per_hz"):
                self.assertAlmostEqual(float(rows[k][key]), 2 * float(rows[shoulder][key]),
                                       delta=1e-17)

    def test_frame_cancellation_before_magnitude(self):
        x = [16000, 0, -16000, 0] * 8
        opposite = [-v for v in x]
        row = self.compare(x + x, x + opposite)[8]
        self.assertEqual(float(row["coherence"]), 0)
        self.assertEqual(row["phase_deg"], "")
        self.assertEqual(float(row["cross_real_per_hz"]), 0)
        self.assertEqual(float(row["cross_imag_per_hz"]), 0)
        row = self.compare(x * 3, x + opposite + x)[8]
        self.assertAlmostEqual(float(row["coherence"]), 1 / 9, delta=1e-14)
        self.assertAlmostEqual(float(row["phase_deg"]), 0, delta=1e-10)

    def test_one_frame_short_padding_and_silent_channel(self):
        x = [16000, 0, -16000, 0] * 8
        y = [0, 8000, 0, -8000] * 8
        full = self.compare(x, y)
        self.assertEqual(full[8]["coherence"], "")
        self.assertAlmostEqual(float(full[8]["phase_deg"]), -90, delta=1e-10)
        short = self.compare(x, y, start=5, end=17, hop=7)
        self.assertTrue(all(row["coherence"] == "" for row in short))
        self.assertTrue(any(row["phase_deg"] for row in short))
        quiet = [0] * len(x)
        for a, b in ((x, quiet), (quiet, y), (quiet, quiet)):
            rows = self.compare(a * 3, b * 3, hop=8)
            for row in rows:
                self.assertEqual((row["coherence"], row["phase_deg"]), ("", ""))
                self.assertEqual(float(row["cross_real_per_hz"]), 0)
                self.assertEqual(float(row["cross_imag_per_hz"]), 0)

    def test_independent_channel_scales(self):
        left = [1, 0, -1, 0] * 32
        right = [0, 1 << 30, 0, -(1 << 30)] * 32
        row = self.compare(left, right, bits=32, hop=5)[8]
        self.assertAlmostEqual(float(row["coherence"]), 1, delta=1e-12)
        self.assertAlmostEqual(float(row["phase_deg"]), -90, delta=1e-10)
        ratio = float(row["right_psd_per_hz"]) / float(row["left_psd_per_hz"])
        self.assertTrue(math.isclose(ratio, 2**60, rel_tol=1e-13))

    def test_tiny_but_measurable_density_below_resolution(self):
        # The strong first window has zero analytical DC. The second has
        # just an impulse near the Hann zero. Four counts put bin 1 over
        # the resolution limit but leave bin 0 below it (no doubling).
        strength = 1 << 30
        main = [strength, 0, -strength, 0] * 32
        for level, resolved in [(1, (False, False)), (4, (False, True)), (10, (True, True))]:
            with self.subTest(level=level):
                signal = main + [0, level] + [0] * 126
                rows = self.compare(signal, signal, bits=32, size=128, hop=128, first=0, last=1)
                for row, ok in zip(rows, resolved):
                    for key in ("left_psd_per_hz", "right_psd_per_hz", "cross_real_per_hz"):
                        self.assertGreater(float(row[key]), 0)
                    self.assertEqual(bool(row["coherence"]), ok)
                    self.assertEqual(bool(row["phase_deg"]), ok)

    def test_negligible_cross_blanks_only_phase(self):
        # Two large opposite contributions cancel exactly. The small third
        # frame leaves a positive cross term on either side of the phase gate.
        level = 1 << 30
        main = [level, 0, -level, 0] * 8
        for small in (128, 512):
            with self.subTest(small=small):
                tail = [small, 0, -small, 0] * 8
                row, = self.compare(main * 2 + tail, main + [-x for x in main] + tail,
                                    bits=32, first=8, last=8)
                ratio = small**2 / (2 * level**2 + small**2)
                self.assertTrue(math.isclose(float(row["coherence"]), ratio**2, rel_tol=1e-10))
                self.assertGreater(float(row["cross_real_per_hz"]), 0)
                self.assertEqual(bool(row["phase_deg"]), ratio > EPS)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
