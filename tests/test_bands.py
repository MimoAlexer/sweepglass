"""Verify octave-band assignment with integers and powers with direct DFTs."""

import csv
import math
from pathlib import Path
import random
import subprocess
import sys
import tempfile
import unittest
import wave


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
DIVISIONS = (1, 3, 6, 12, 24)
HEADER = ("band_index,center_hz,lower_hz,upper_hz,first_bin,last_bin,bins,frames,"
          "mean_power,rms,rms_dbfs,max_power,max_frame,max_time_s").split(",")


def group_index(k, rate, n, divisions):
    """Classify rational frequencies without evaluating a floating logarithm."""
    if not k:
        return None
    # For R = (f / 1000) ** (2D), group j satisfies 2**(2j-1) <= R < 2**(2j+1).
    # Find the exact floor of log2(R) by comparing integer bit lengths.
    num = (k * rate)**(2 * divisions)
    den = (1000 * n)**(2 * divisions)
    exponent = num.bit_length() - den.bit_length()
    if (num << max(0, -exponent)) < (den << max(0, exponent)):
        exponent -= 1
    return (exponent + 1) // 2


def frame_power(samples, m, n, bins):
    """Calculate DFT bin energy and a separate Parseval integral in the time domain."""
    w = [math.sin(math.pi * j / m)**2 for j in range(m)]
    norm = math.fsum(v*v for v in w)
    data = [v * weight for v, weight in zip(samples, w)]
    powers = {}
    for k in bins:
        angles = [math.tau * ((j * k) % n) / n for j in range(len(data))]
        real = math.fsum(x * math.cos(t) for x, t in zip(data, angles))
        imag = math.fsum(x * math.sin(t) for x, t in zip(data, angles))
        factor = 1 if k in (0, n // 2) else 2
        powers[k] = factor * (real * real + imag * imag) / (n * norm)
    energy = math.fsum(x*x for x in data) / norm
    return powers, energy


def read_csv(path, header=None):
    with path.open(encoding="ascii", newline="") as file:
        reader = csv.DictReader(file)
        if header is not None and reader.fieldnames != header:
            raise AssertionError(reader.fieldnames)
        return list(reader)


class BandTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="sweepglass octave bands ")
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.source = self.root / "input.wav"

    def invoke(self, *args):
        cmd = [BINARY, self.source, "--quiet", "--force", *args]
        result = subprocess.run(list(map(str, cmd)), cwd=self.root, timeout=30, capture_output=True)
        self.assertEqual(result.returncode, 0, f"{result.args!r}\n{result.stderr!r}")

    def close(self, value, expected, absolute=1e-28):
        self.assertTrue(math.isclose(float(value), expected, rel_tol=1e-10, abs_tol=absolute),
                        (value, expected))

    def check(self, x, *, right=None, bits=16, rate=8000, m=32, n=128, hop=11, start=0,
              end=None, first=0, last=None, divisions=None, fractional=False):
        end = len(x) if end is None else end
        last = n // 2 if last is None else last
        d = 3 if divisions is None else divisions
        samples = x
        options = ["--fft", n, "--window", m, "--hop", hop,
                   "--start-sample", start, "--end-sample", end]
        if divisions is not None:
            options.extend(["--bands-per-octave", d])
        if right is not None:
            self.assertEqual(len(x), len(right))
            samples = (v for frame in zip(x, right) for v in frame)
            options.extend(["--channel", "side"])
        bias = 128 if bits == 8 else 0
        with wave.open(str(self.source), "wb") as file:
            file.setparams((1 if right is None else 2, bits // 8, rate, len(x), "NONE", "not compressed"))
            file.writeframes(b"".join((v + bias).to_bytes(bits // 8, "little", signed=bits != 8)
                                      for v in samples))
        width = rate / n
        full = first == 0 and last == n // 2
        if not full:
            margin = width / 4 if fractional else 0
            options.extend(["--min-hz", first * width - margin, "--max-hz", last * width + margin])
        output = self.root / "fractional bands.csv"
        self.invoke("--bands", output, *options)
        previous = output.read_bytes()
        self.invoke(*options, "--bands", output, "--psd", "welch.csv", "--features", "frames.csv")
        self.assertEqual(previous, output.read_bytes())
        rows = read_csv(output, HEADER)
        psd = read_csv(self.root / "welch.csv")
        features = read_csv(self.root / "frames.csv")

        starts = range(start, max(start + 1, end - m + 1), hop)
        count = len(starts)
        bins = range(first, last + 1)
        scale = 1 << (bits - 1)
        signal = ([v / scale for v in x] if right is None else
                  [(a - b) / (2 * scale) for a, b in zip(x, right)])
        frames = [frame_power(signal[i:min(i + m, end)], m, n, bins) for i in starts]
        groups = {}
        for k in bins:
            groups.setdefault(group_index(k, rate, n, d), []).append(k)
        self.assertEqual(len(rows), len(groups))
        self.assertEqual(len(features), count)
        self.assertEqual([int(r["bin"]) for r in psd], list(bins))
        for row, (index, members) in zip(rows, groups.items()):
            if index is None:
                self.assertEqual([row[k] for k in ("band_index", "lower_hz", "upper_hz")], [""] * 3)
                self.assertEqual(float(row["center_hz"]), 0)
            else:
                self.assertEqual(int(row["band_index"]), index)
                for key, delta in (("lower_hz", -0.5), ("center_hz", 0), ("upper_hz", 0.5)):
                    self.close(row[key], 1000 * 2**((index + delta) / d))
            self.assertEqual(tuple(int(row[key]) for key in HEADER[4:8]),
                             (members[0], members[-1], len(members), count))
            powers = [math.fsum(frame[k] for k in members) for frame, _ in frames]
            expected = math.fsum(powers) / count
            self.close(row["mean_power"], expected)
            self.close(row["mean_power"], math.fsum(float(psd[k - first]["mean_power"]) for k in members))
            self.close(row["max_power"], max(powers))
            mean = float(row["mean_power"])
            self.assertGreaterEqual(mean, 0)
            self.close(row["rms"], math.sqrt(mean))
            if mean:
                self.assertAlmostEqual(float(row["rms_dbfs"]), 10 * math.log10(mean), delta=1e-9)
            else:
                self.assertEqual(float(row["rms_dbfs"]), -math.inf)
            winner = int(row["max_frame"])
            self.assertTrue(0 <= winner < count)
            self.close(powers[winner], max(powers))
            # Do not use DFT roundoff to break ties among theoretical nulls.
            if max(powers) > 1e-24 or all(v == 0 for v in powers):
                self.assertEqual(winner, powers.index(max(powers)))
            self.close(row["max_time_s"], (starts[winner] + m / 2) / rate)
        total = math.fsum(float(row["mean_power"]) for row in rows)
        self.close(total, math.fsum(float(row["band_power"]) for row in features) / count)
        self.close(total, math.fsum(float(row["psd_per_hz"]) * width for row in psd))
        if full:
            self.close(total, math.fsum(energy for _, energy in frames) / count)
        return rows

    def test_divisions_and_default_across_overlapping_padded_frames(self):
        rng = random.Random(901)
        signal = [rng.randrange(-8388608, 8388608) for _ in range(253)]
        options = dict(bits=24, rate=44100, start=13, end=213, m=32, n=128, hop=11)
        default = self.check(signal, **options)
        for d in DIVISIONS:
            with self.subTest(divisions=d):
                rows = self.check(signal, divisions=d, **options)
                if d == 3:
                    self.assertEqual(rows, default)
                if d == 24:
                    indices = [int(r["band_index"]) for r in rows[1:]]
                    self.assertGreater(indices[1] - indices[0], 1)
                    self.assertLess(len(rows), 65)

    def test_either_side_of_fractional_band_edges(self):
        signal = [0] * 32 + [20000] + [0] * 31
        for d in DIVISIONS:
            # Adjacent integer sample rates put bin 1 immediately to either
            # side of the boundary between the -1 and 0 bands.
            edge = 64000 * 2**(-0.5 / d)
            for rate, expected in ((math.floor(edge), -1), (math.ceil(edge), 0)):
                with self.subTest(rate=rate, divisions=d):
                    row, = self.check(signal, rate=rate, m=64, n=64, hop=64, first=1, last=1,
                                      divisions=d)
                    self.assertEqual(int(row["band_index"]), expected)

    def test_cropped_band_preserves_nominal_edges(self):
        rng = random.Random(785)
        signal = [rng.randrange(-21000, 21000) for _ in range(235)]
        row, = self.check(signal, start=19, end=208, first=14, last=20, divisions=1, fractional=True)
        self.assertEqual(int(row["band_index"]), 0)
        self.close(row["lower_hz"], 1000 / math.sqrt(2))
        self.close(row["upper_hz"], 1000 * math.sqrt(2))
        self.assertEqual(int(row["bins"]), 7)

    def test_dc_only_nyquist_only_and_unequal_levels(self):
        dc = [0, 16384, -8192, 0]
        alternating = [4096, 0, 16384, 8192]
        signal = [a + b * (-1)**i for a, b in zip(dc, alternating) for i in range(64)]
        for k, levels, peak in ((0, dc, 1), (32, alternating, 2)):
            with self.subTest(k=k):
                row, = self.check(signal, m=64, n=64, rate=8192, hop=64, first=k, last=k)
                expected = (2 / 3) * sum((v / 32768)**2 for v in levels) / len(levels)
                self.close(row["mean_power"], expected)
                self.assertEqual(int(row["max_frame"]), peak)

    def test_peak_of_sum_and_earliest_repeated_maximum(self):
        # These two tones and their Hann shoulders all land in the 1 kHz
        # octave. Each single-tone frame has a larger individual peak than
        # the combined frame. Only the combined frame has the largest sum.
        def block(a, b):
            return [round(a * math.cos(math.tau * 13 * i / 128)
                          + b * math.cos(math.tau * 19 * i / 128)) for i in range(128)]

        combined = block(15000, 15000)
        signal = [32767] * 9 + block(19000, 0) + block(0, 20000) + combined * 2 + [-32768] * 77
        row, = self.check(signal, m=128, n=128, hop=128, start=9, end=552,
                          first=12, last=22, divisions=1)
        self.assertEqual(int(row["max_frame"]), 2)
        self.close(row["max_time_s"], (9 + 2 * 128 + 64) / 8000)
        self.assertAlmostEqual(float(row["max_power"]), (15000 / 32768)**2, delta=1e-5)

    def test_short_stereo_side_uses_only_real_samples(self):
        left = [32767] * 8 + [232, -5312, -1204, 7602, 11, 0, 221] + [-32768] * 70
        right = [12700] * 8 + [-137, 3401, 276, -151, 93, 2022, 0] + [876] * 70
        rows = self.check(left, right=right, rate=48000, m=64, n=256, hop=13,
                          start=8, end=15, divisions=6)
        self.assertTrue(all(row["frames"] == "1" for row in rows))
        for row in rows:
            self.close(row["max_time_s"], (8 + 32) / 48000)

    def test_silence_and_single_pcm32_count(self):
        silent = self.check([0] * 104, bits=32, divisions=12)
        for row in silent:
            self.assertEqual(float(row["mean_power"]), 0)
            self.assertEqual(float(row["rms_dbfs"]), -math.inf)
            self.assertEqual(int(row["max_frame"]), 0)
        tiny = self.check([0] * 32 + [1] + [0] * 31, bits=32, m=64, n=128, divisions=24)
        for row in tiny:
            self.assertGreater(float(row["mean_power"]), 0)
            self.assertLess(float(row["rms_dbfs"]), -180)

    def test_sparse_octave_indices_at_extreme_rates(self):
        for rate in (1, (1 << 32) - 1):
            with self.subTest(rate=rate):
                rows = self.check([0] * 8 + [90] + [0] * 7, bits=8, rate=rate,
                                  m=16, n=16, hop=16, divisions=24)
                self.assertEqual(len(rows), 9)
                self.assertGreater(abs(int(rows[1]["band_index"])), 300)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
