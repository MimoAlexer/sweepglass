"""Check signed, linear stereo delay estimates against exact integer lag sums."""

import csv
from fractions import Fraction
import math
from pathlib import Path
import random
import subprocess
import sys
import tempfile
import unittest
import wave


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
HEADER = ("frame,start_sample,time_s,valid_samples,max_lag,lag_samples,"
          "lag_ms,correlation,runner_up_abs").split(",")


def direct(left, right, limit):
    """Demean with no rounding and sum only pairs sharing a real time index."""
    n = len(left)
    if n < 4:
        return None
    a, b = sum(left), sum(right)
    x = [n * v - a for v in left]
    y = [n * v - b for v in right]
    product = sum(v*v for v in x) * sum(v*v for v in y)
    if not product:
        return None
    dots = {}
    for lag in range(-limit, limit + 1):
        pairs = zip(x[max(0, -lag):], y[max(0, lag):])
        dots[lag] = sum(u * v for u, v in pairs)

    # An absolute score is within 1e-12 of the maximum precisely when
    # its squared numerator deficit times 10^24 is at most the energy product.
    best = max(map(abs, dots.values()))
    tied = [k for k, dot in dots.items() if (best - abs(dot))**2 * 10**24 <= product]
    winner = min(tied, key=lambda lag: (abs(lag), lag))
    other = max(abs(dot) for k, dot in dots.items() if k != winner)
    denominator = math.sqrt(product)
    return winner, dots[winner] / denominator, other / denominator


class DelayTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="sweepglass delay ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / "stereo recording.wav"

    def check(self, left, right, *, bits=16, rate=8000, m=64, n=None, hop=None, limit=None,
              first=0, end=None, seconds=None):
        self.assertEqual(len(left), len(right))
        n = m if n is None else n
        hop = m if hop is None else hop
        end = len(left) if end is None else end
        with wave.open(str(self.source), "wb") as stream:
            stream.setparams((2, bits // 8, rate, len(left), "NONE", "not compressed"))
            bias = 128 if bits == 8 else 0
            stream.writeframes(b"".join((x + bias).to_bytes(bits // 8, "little", signed=bits != 8)
                                        for pair in zip(left, right) for x in pair))
        target = self.root / "delays.csv"
        args = [BINARY, self.source, "--quiet", "--force", "--delay", target,
                "--fft", n, "--window", m, "--hop", hop]
        if limit is not None:
            args.extend(["--max-lag", limit])
        if seconds:
            first, end = [math.ceil(rate * Fraction(v)) for v in seconds]
            args.extend(["--start-s", seconds[0], "--end-s", seconds[1]])
        elif first or end != len(left):
            args.extend(["--start-sample", first, "--end-sample", end])
        result = subprocess.run(list(map(str, args)), cwd=self.root, timeout=30, capture_output=True)
        self.assertEqual(result.returncode, 0, f"{result.args!r}\n{result.stderr!r}")
        with target.open(encoding="ascii", newline="") as stream:
            reader = csv.DictReader(stream)
            self.assertEqual(reader.fieldnames, HEADER)
            rows = list(reader)
        starts = range(first, max(first + 1, end - m + 1), hop)
        self.assertEqual(len(rows), len(starts))
        requested = min(64, m // 2) if limit is None else limit
        for frame, (row, start) in enumerate(zip(rows, starts)):
            stop = min(start + m, end)
            valid = stop - start
            bound = min(requested, valid // 2)
            self.assertEqual(tuple(int(row[k]) for k in ("frame", "start_sample", "valid_samples", "max_lag")),
                             (frame, start, valid, bound))
            self.assertAlmostEqual(float(row["time_s"]), (start + m / 2) / rate, delta=1e-12)
            expected = direct(left[start:stop], right[start:stop], bound)
            if expected is None:
                self.assertEqual([row[k] for k in HEADER[5:]], [""] * 4)
            else:
                lag, score, runner = expected
                self.assertEqual(int(row["lag_samples"]), lag, row)
                self.assertAlmostEqual(float(row["lag_ms"]), 1000 * lag / rate, delta=1e-10)
                self.assertAlmostEqual(float(row["correlation"]), score, delta=2e-11)
                self.assertAlmostEqual(float(row["runner_up_abs"]), runner, delta=2e-11)
        return rows

    def test_signed_shifts_at_both_inclusive_limits_and_polarity(self):
        packet = [1400, -12000, 7000, 8100, -1400, 12000, -7000, -8100]
        a, b = [], []
        cases = [(13, 1), (-11, -1), (0, -1), (64, 1), (-64, 1)]
        for lag, sign in cases:
            left, right = [0] * 128, [0] * 128
            start = 16 + max(0, -lag)
            left[start:start + len(packet)] = packet
            right[start + lag:start + lag + len(packet)] = [sign * v for v in packet]
            a.extend(left)
            b.extend(right)
        rows = self.check(a, b, m=128, rate=44100)
        for row, (lag, sign) in zip(rows, cases):
            self.assertEqual(int(row["lag_samples"]), lag)
            self.assertAlmostEqual(float(row["correlation"]), sign, delta=1e-12)

    def test_lag_cap_and_equal_zero_scores_inside_search(self):
        a, b = [0] * 256, [0] * 256
        a[20:24] = b[102:106] = [4000, -17000, 3000, 10000]
        # The nonconstant pair has no nonzero dot product inside +/-64.
        row, = self.check(a, b, m=256, n=1024)
        self.assertEqual(int(row["max_lag"]), 64)
        self.assertEqual(int(row["lag_samples"]), 0)
        # The FFT of a disjoint pair may leave machine-level roundoff.
        self.assertAlmostEqual(float(row["runner_up_abs"]), 0, delta=1e-14)
        row, = self.check(a, b, m=256, n=1024, limit=82)
        self.assertEqual(int(row["lag_samples"]), 82)
        self.assertAlmostEqual(float(row["correlation"]), 1, delta=1e-12)

    def test_opposite_edges_do_not_wrap(self):
        a, b = [0] * 64, [0] * 64
        a[1:3] = b[61:63] = [30000, -30000]
        a[24:26] = b[29:31] = [3000, -3000]
        row, = self.check(a, b, limit=9)
        self.assertEqual(int(row["lag_samples"]), 5)
        self.assertAlmostEqual(float(row["correlation"]), 1 / 101, delta=1e-12)
        self.assertAlmostEqual(float(row["runner_up_abs"]), 0.5 / 101, delta=1e-12)

    def test_equal_magnitudes_prefer_shorter_then_negative(self):
        for shifts, expected in (((-6, 6), -6), ((-4, 2), 2), ((-6, 0, 6), 0)):
            with self.subTest(shifts=shifts):
                left, right = [0] * 32, [0] * 32
                left[14:16] = [5000, -5000]
                for k in shifts:
                    right[14 + k:16 + k] = [-5000, 5000] if k < 0 else [5000, -5000]
                row, = self.check(left, right, m=32, limit=8)
                self.assertEqual(int(row["lag_samples"]), expected)
                self.assertAlmostEqual(abs(float(row["correlation"])), float(row["runner_up_abs"]),
                                       delta=1e-12)

    def test_close_lags_just_inside_and_outside_tie_tolerance(self):
        strong = 10**9
        for weak, expected in [(500000, 2), (3000000, 14)]:
            with self.subTest(weak=weak):
                left, right = [0] * 64, [0] * 64
                left[24:28] = [strong, -strong, weak, -weak]
                right[26:28] = [strong, -strong]
                right[38:42] = [strong, -strong, 1, -1]
                row, = self.check(left, right, bits=32)
                self.assertEqual(int(row["lag_samples"]), expected)
                difference = float(row["runner_up_abs"]) - abs(float(row["correlation"]))
                if expected == 2:
                    self.assertTrue(0 < difference < 1e-12, difference)
                else:
                    self.assertLess(difference, -1e-12)

    def test_runner_up_includes_immediate_neighbors(self):
        pulse = [1000] * 12 + [-1000] * 12
        a, b = [0] * 64, [0] * 64
        a[10:34] = b[13:37] = pulse
        row, = self.check(a, b)
        self.assertEqual(int(row["lag_samples"]), 3)
        self.assertAlmostEqual(float(row["runner_up_abs"]), 21 / 24, delta=1e-12)

    def test_fractional_short_crops_and_minimum_valid_length(self):
        # At 44100 Hz the first fractional crop selects samples [12, 27).
        # DC removal and lag limits must ignore the unselected audio and pad.
        a = [32767] * 12 + [1000] * 15 + [-32768] * 70
        b = [-32768] * 12 + [-2000] * 15 + [32767] * 70
        a[14:16] = [7000, -5000]
        b[21:23] = [4000, -8000]
        row, = self.check(a, b, m=64, n=256, hop=9, rate=44100, limit=31,
                          seconds=(".00025", ".00061"))
        self.assertEqual((int(row["valid_samples"]), int(row["lag_samples"])), (15, 7))
        self.assertAlmostEqual(float(row["correlation"]), 1, delta=1e-12)
        a, b = list(range(48)), list(reversed(range(48)))
        for stop, length in ((".00029", 1), (".00031", 2), (".00034", 3), (".00036", 4)):
            with self.subTest(length=length):
                row, = self.check(a, b, m=32, rate=44100, seconds=(".00025", stop))
                self.assertEqual(int(row["valid_samples"]), length)
                self.assertEqual(bool(row["correlation"]), length == 4)

    def test_constant_channels_and_one_count_motion_near_both_rails(self):
        high, low = (1 << 31) - 1, -(1 << 31)
        noise = [i % 3 - 1 for i in range(64)]
        a = [0] * 64 + [high] * 64 + noise + [high] * 64
        b = [0] * 64 + noise + [low] * 64 + [low] * 64
        self.assertTrue(all(row["correlation"] == "" for row in self.check(a, b, bits=32)))
        # A non-power-of-two real length gives a fractional mean only one
        # count away from the limits of signed PCM32.
        a, b = [high] * 497, [low] * 497
        for i in (2, 17, 22, 132, 181, 292, 401):
            a[i] -= 1
            b[i + 11] += 1
        row, = self.check(a, b, m=512, n=2048, bits=32)
        self.assertEqual(int(row["lag_samples"]), 11)
        self.assertLess(float(row["correlation"]), -0.99)

    def test_odd_hop_random_crops_and_ignored_tail(self):
        rng = random.Random(302)
        for bits, limit in ((8, None), (16, 1), (24, 9), (32, 31)):
            with self.subTest(bits=bits, limit=limit):
                scale = 1 << (bits - 1)
                left, right = [[rng.randrange(-scale, scale) for _ in range(254)] for _ in range(2)]
                # Eleven windows of length 64 followed by eight unused samples.
                rows = self.check(left, right, bits=bits, rate=48000, n=256, hop=13,
                                  first=17, end=219, limit=limit)
                self.assertEqual(len(rows), 11)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
