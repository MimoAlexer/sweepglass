"""Independent four-phase peak search on selected WAV sample frames."""

import math
from pathlib import Path
import random
import subprocess
import sys
import tempfile
import unittest

if __package__:
    from .test_cli import fmt, pcm, read_csv, wav
    from .test_float_oracle import RATE, ieee
else:
    from test_cli import fmt, pcm, read_csv, wav
    from test_float_oracle import RATE, ieee


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
HEADER = ("channel,speaker,start_sample,end_sample_exclusive,samples,sample_peak,"
          "sample_peak_dbfs,sample_peak_sample,true_peak,true_peak_dbtp,true_peak_sample,"
          "true_peak_quarter,true_peak_time_s,over_full_scale").split(",")


def coefficients(quarter):
    # sin(pi*(k-f)) = (-1)**(k+1) * sin(pi*f). The constant
    # sin(pi*f)/pi cancels on normalization. Expand cos(2a) in cos(a).
    taps = []
    for k in range(-15, 17):
        d = k - quarter / 4
        c = math.cos(math.pi * d / 16)
        window = .34 + .50*c + .16*c*c
        taps.append((1 if k % 2 else -1) * window / d)
    scale = math.fsum(taps)
    return [v / scale for v in taps]


PHASES = [coefficients(q) for q in (1, 2, 3)]


def trace(x):
    padded = [x[0]] * 15 + x + [x[-1]] * 15
    magnitudes = []
    for i, center in enumerate(x[:-1]):
        magnitudes.append(abs(center))
        # Centering enforces unit DC gain even on exact full-scale plateaus.
        delta = [v - center for v in padded[i:i+32]]
        for taps in PHASES:
            y = center + math.fsum(a * b for a, b in zip(delta, taps))
            magnitudes.append(abs(y))
    magnitudes.append(abs(x[-1]))
    return magnitudes


def seconds(quarters, rate):
    rounded = (quarters * 10**12 + 2 * rate) // (4 * rate)
    return f"{rounded // 10**12}.{rounded % 10**12:012d}"


def burst(center, n=131):
    return [math.cos(math.pi * (i - center) / 2) * math.exp(-((i - center) / 17)**2)
            for i in range(n)]


class TruePeakTests(unittest.TestCase):
    def close(self, actual, expected):
        self.assertTrue(math.isclose(float(actual), expected, abs_tol=0., rel_tol=8e-14),
                        (actual, expected))

    def check_row(self, row, x, start, rate):
        self.assertEqual(int(row["start_sample"]), start)
        self.assertEqual(int(row["end_sample_exclusive"]), start + len(x))
        self.assertEqual(int(row["samples"]), len(x))
        peaks = trace(x)
        sample, peak = max(peaks[::4]), max(peaks)
        first_stored = peaks[::4].index(sample)
        self.assertEqual(float(row["sample_peak"]), sample)
        self.assertEqual(int(row["sample_peak_sample"]), start + first_stored)
        self.close(row["true_peak"], peak)
        self.assertGreaterEqual(float(row["true_peak"]), sample)
        self.assertEqual(row["over_full_scale"], str(int(peak > 1)))
        for key, value in (("sample_peak_dbfs", sample), ("true_peak_dbtp", peak)):
            if value:
                self.assertAlmostEqual(float(row[key]), 20 * math.log10(value), delta=2e-10)
            else:
                self.assertEqual(row[key], "-inf")
        q = int(row["true_peak_quarter"])
        self.assertIn(q, range(4))
        quarter = 4 * int(row["true_peak_sample"]) + q
        index = quarter - 4 * start
        self.assertIn(index, range(len(peaks)))
        # Two separately evaluated fractional maxima may differ by a few
        # ulps. The chosen position must itself attain the reference peak.
        self.close(peaks[index], peak)
        if index != peaks.index(peak):
            self.assertNotEqual(peaks[index], peak, "exact ties must choose the earlier point")
        self.assertEqual(row["true_peak_time_s"], seconds(quarter, rate))
        return index

    def check(self, channels, *, bits=64, floating=True, start=29, tail=23,
              rate=44100, mask=None, speakers=None):
        folder = tempfile.TemporaryDirectory(prefix="sweepglass true peak ")
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        path = root / "source.wav"
        n = len(channels[0])
        self.assertTrue(all(len(c) == n for c in channels))
        full = [[.875] * start + channel + [-.9375] * tail for channel in channels]
        args = [BINARY, path, "--quiet", "--start-sample", start, "--end-sample", start + n]
        if floating:
            rate = RATE
            data, decoded = ieee(full, bits, mask)
            selected = list(map(list, zip(*decoded[start:start+n])))
            args.append("--allow-float")
        else:
            scale = 1 << (bits - 1)
            values = [[min(scale-1, max(-scale, round(v * scale))) for v in c] for c in full]
            selected = [[v / scale for v in c[start:start+n]] for c in values]
            data = wav(fmt(bits, len(full), rate), pcm((v for pair in zip(*values) for v in pair), bits))
        path.write_bytes(data)

        def run(*options):
            cmd = list(map(str, [*args, *options]))
            proc = subprocess.run(cmd, cwd=root, capture_output=True, timeout=15)
            self.assertEqual(proc.returncode, 0, f"{cmd!r}\n{proc.stderr!r}")

        run("--true-peaks", "independent.csv")
        run("--true-peaks", "joint.csv", "--channel-stats", "stats.csv", "--channel", len(full),
            "--features", "features.csv", "--fft", 128, "--window", 64, "--hop", 21,
            "--min-hz", 750, "--max-hz", 3000)
        original = root / "independent.csv"
        self.assertEqual(original.read_bytes(), (root / "joint.csv").read_bytes())
        header, rows = read_csv(original)
        self.assertEqual(header, HEADER)
        self.assertEqual(len(rows), len(full))
        self.assertEqual([r["speaker"] for r in rows], speakers or [""] * len(full))
        stats = read_csv(root / "stats.csv")[1]
        indices = []
        for i, (row, x) in enumerate(zip(rows, selected)):
            self.assertEqual(row["channel"], str(i+1))
            self.assertEqual(row["sample_peak_sample"], stats[i]["peak_sample"])
            self.assertEqual(float(row["sample_peak"]), float(stats[i]["peak"]))
            indices.append(self.check_row(row, x, start, rate))
        return rows, indices

    def test_quarter_rate_bursts_and_near_unity_threshold(self):
        channels = [[.82 * x for x in burst(64 + q/4)] for q in range(4)]
        half = burst(64.5)
        base = max(trace(half))
        for target in (1 - 1e-8, 1 + 1e-8, 1.12):
            channels.append([x * (target / base) for x in half])
        rows, positions = self.check(channels)
        self.assertEqual(positions, [256, 257, 258, 259, 258, 258, 258])
        self.assertEqual([r["over_full_scale"] for r in rows[-3:]], ["0", "1", "1"])
        self.assertLess(float(rows[-1]["sample_peak"]), .8)
        self.assertGreater(float(rows[-1]["true_peak_dbtp"]), 0)

    def test_single_sample_zero_rails_and_exact_integer_ties(self):
        rows, pos = self.check([[0.], [-1.], [1.], [2.**-930]])
        self.assertEqual(pos, [0] * 4)
        self.assertTrue(all(r["over_full_scale"] == "0" for r in rows))
        repeated = [0.] * 17 + [.75] + [0.] * 41 + [-.75] + [0.] * 17
        _, pos = self.check([[-1.] * 77, [1.] * 77, [0.] * 77, repeated])
        self.assertEqual(pos, [0, 0, 0, 68])
        _, pos = self.check([[-1.]], floating=False, bits=16, rate=8192, start=1)
        self.assertEqual(pos, [0])

    def test_endpoint_extension_short_windows_and_stored_precision(self):
        rng = random.Random(1164)
        for n in (2, 3, 15, 16, 17, 32, 49):
            with self.subTest(length=n):
                x = [rng.uniform(-.7, .7) for _ in range(n)]
                self.check([x, x[::-1], [.03125] * n], bits=32)
        for bits in (8, 16, 24, 32):
            with self.subTest(bits=bits):
                x = [rng.uniform(-.85, .85) for _ in range(153)]
                self.check([x, x[::-1]], floating=False, bits=bits, start=0, tail=0)

    def test_named_speakers_and_earliest_equal_fractional_peak(self):
        x = [0.] * 25 + [.75, .75] + [0.] * 39 + [.75, .75] + [0.] * 25
        rng = random.Random(6137)
        channels = [x] + [[rng.uniform(-.8, .8) for _ in x] for _ in range(5)]
        _, pos = self.check(channels, mask=0x60f, speakers=["FL", "FR", "FC", "LFE", "SL", "SR"])
        self.assertEqual(pos[0], 25 * 4 + 2)

    def test_decoder_block_crossing_and_unframed_tail(self):
        x = [0.] * 8236
        x[8191:8193] = [.91, .91]
        y = [0.] * len(x)
        y[-3:-1] = [-.86, -.86]
        _, pos = self.check([x, y], floating=False, bits=24, start=73)
        self.assertEqual(pos, [8191 * 4 + 2, (len(y) - 3) * 4 + 2])


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
