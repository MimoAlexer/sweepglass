"""Black-box checks for Sweepglass, using only Python's standard library.

Run from the project root: python3 tests/test_oracle.py ./sweepglass
"""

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


BINARY = Path("sweepglass").resolve()
FIELDS = ["frame", "start_sample", "time_s", "bin", "frequency_hz", "amplitude", "dbfs"]
INTEGERS = {"frame", "start_sample", "bin", "rank"}
SCALE = 32768


def pcm(value):
    """Round a signal to the exact integer that will be stored in the WAV."""
    return max(-SCALE, min(SCALE - 1, round(value * SCALE)))


def tone(size, cycles, level, count=None):
    return [pcm(level * math.sin(math.tau * cycles * i / size + 0.37))
            for i in range(count if count is not None else size)]


def direct_amplitude(samples, k):
    """One bin by direct summation on *quantized* samples, independent of the FFT.

    Use sin² for the periodic Hann and its analytic sum N/2. The sign of
    the imaginary term does not affect the magnitude.
    """
    n = len(samples)
    weighted = [value / SCALE * math.sin(math.pi * j / n) ** 2
                for j, value in enumerate(samples)]
    angles = [math.tau * k * j / n for j in range(n)]
    real = math.fsum(x * math.cos(a) for x, a in zip(weighted, angles))
    imag = math.fsum(x * math.sin(a) for x, a in zip(weighted, angles))
    factor = 2 if k in (0, n // 2) else 4
    return math.hypot(real, imag) * factor / n


class OracleTests(unittest.TestCase):
    def read_csv(self, path, header):
        with path.open(newline="", encoding="utf-8") as source:
            rows = csv.DictReader(source)
            self.assertEqual(rows.fieldnames, header)
            return [{key: int(value) if key in INTEGERS else float(value)
                     for key, value in row.items()} for row in rows]

    def analyze(self, samples, size, hop, *, rate=8192, right=None, channel="mix",
                top=4, floor=-60, full=False):
        """Invoke the executable with fresh paths, never an in-process FFT."""
        with tempfile.TemporaryDirectory() as tmp:
            wav = Path(tmp) / "signal.wav"
            peaks = Path(tmp) / "peaks.csv"
            bins = Path(tmp) / "bins.csv"
            if right is not None:
                self.assertEqual(len(samples), len(right))
                samples = [s for pair in zip(samples, right) for s in pair]
            with wave.open(str(wav), "wb") as out:
                out.setnchannels(1 if right is None else 2)
                out.setsampwidth(2)
                out.setframerate(rate)
                out.writeframes(struct.pack(f"<{len(samples)}h", *samples))
            command = [str(BINARY), str(wav), "--fft", str(size), "--hop", str(hop),
                       "--channel", channel, "--top", str(top), "--floor-db", str(floor),
                       "--peaks", str(peaks)]
            if full:
                command.extend(["--spectrum", str(bins)])
            result = subprocess.run(command, capture_output=True, text=True, timeout=15)
            self.assertEqual(result.returncode, 0, f"{command!r}\n{result.stderr}")
            peak_rows = self.read_csv(peaks, FIELDS + ["rank"])
            bin_rows = self.read_csv(bins, FIELDS) if full else []
            return peak_rows, bin_rows

    def check_location(self, row, frame, k, size, hop, rate=8192):
        self.assertEqual(row["frame"], frame)
        self.assertEqual(row["start_sample"], frame * hop)
        self.assertAlmostEqual(row["time_s"], (frame * hop + size / 2) / rate,
                               delta=1e-10)
        self.assertEqual(row["bin"], k)
        self.assertAlmostEqual(row["frequency_hz"], k * rate / size, delta=1e-10)

    def check_level(self, row, expected, tolerance=1e-10):
        self.assertAlmostEqual(row["amplitude"], expected, delta=tolerance)
        if expected == 0:
            self.assertEqual(row["dbfs"], -math.inf)
        elif expected > 1e-8:
            self.assertAlmostEqual(row["dbfs"], 20 * math.log10(row["amplitude"]),
                                   delta=1e-8)

    def test_each_bin_matches_direct_dft(self):
        rng = random.Random(8191)
        # Includes an exact frame, overlapping odd hops, an unused tail,
        # and a short file whose one frame needs right zero-padding.
        for size, hop, count in [(16, 16, 16), (32, 7, 51), (64, 13, 107), (32, 8, 9)]:
            with self.subTest(size=size, hop=hop, count=count):
                samples = [rng.randrange(-SCALE, SCALE) for _ in range(count)]
                peaks, rows = self.analyze(samples, size, hop, rate=44100, floor=-15, full=True)
                padded = samples + [0] * max(0, size - count)
                starts = range(0, len(padded) - size + 1, hop)
                width = size // 2 + 1
                self.assertEqual(len(rows), len(starts) * width)
                expected_peaks = []
                for frame, start in enumerate(starts):
                    window = padded[start:start + size]
                    ref = [direct_amplitude(window, k) for k in range(width)]
                    for k, level in enumerate(ref):
                        row = rows[frame * width + k]
                        self.check_location(row, frame, k, size, hop, 44100)
                        self.check_level(row, level)

                    # These seeded spectra have no ties. Rank the reference
                    # maxima independently, including frames below the floor.
                    maxima = [k for k, level in enumerate(ref)
                              if level >= 10 ** (-15 / 20)
                              and (k == 0 or level > ref[k - 1])
                              and (k == width - 1 or level > ref[k + 1])]
                    maxima.sort(key=lambda k: -ref[k])
                    expected_peaks.extend((frame, k, rank)
                                          for rank, k in enumerate(maxima[:4], 1))
                self.assertEqual([(p["frame"], p["bin"], p["rank"]) for p in peaks],
                                 expected_peaks)

    def test_centered_tone_amplitude_and_odd_hops(self):
        size, hop, k, rate = 1024, 257, 21, 48000
        samples = tone(size, k, 0.75, size + 3 * hop + 79)
        rows, _ = self.analyze(samples, size, hop, rate=rate)
        self.assertEqual(len(rows), 4)
        for frame, row in enumerate(rows):
            self.check_location(row, frame, k, size, hop, rate)
            # Rounding each sample to half an LSB costs at most one LSB
            # after positive window weighting and one-sided doubling.
            self.check_level(row, 0.75, 1 / SCALE)
            self.assertEqual(row["rank"], 1)

    def test_largest_transform_with_changing_levels(self):
        # Each input frame spans more than 64 KiB of PCM data. Three
        # different levels make stale data and bad overlap copies visible.
        size, hop, k = 65536, 32768, 5217
        levels = [0.25, 0.625, 0.375]
        samples = [pcm(levels[i // hop] * math.sin(math.tau * k * i / size))
                   for i in range(3 * hop)]
        rows, _ = self.analyze(samples, size, hop, top=1)
        self.assertEqual(len(rows), 2)
        for frame, row in enumerate(rows):
            start = frame * hop
            self.check_location(row, frame, k, size, hop)
            self.check_level(row, direct_amplitude(samples[start:start + size], k))

    def test_simultaneous_tones_rank_limit_and_floor(self):
        size = 256
        tones = [(29, 0.50), (72, 0.25), (11, 0.125)]
        samples = [pcm(sum(a * math.cos(math.tau * k * i / size) for k, a in tones))
                   for i in range(size)]
        for top, floor, keep in [(4, -60, 3), (2, -60, 2), (4, -10, 1), (4, -3, 0)]:
            with self.subTest(top=top, floor=floor):
                rows, _ = self.analyze(samples, size, size, top=top, floor=floor)
                self.assertEqual(len(rows), keep)
                for rank, (row, (k, level)) in enumerate(zip(rows, tones), 1):
                    self.assertEqual(row["rank"], rank)
                    self.check_location(row, 0, k, size, size)
                    self.check_level(row, level, 1 / SCALE)

    def test_fractional_tones_use_actual_bin_height(self):
        size, hop = 128, 43
        for cycles, k in [(12.375, 12), (12.625, 13)]:
            with self.subTest(cycles=cycles):
                samples = tone(size, cycles, 0.53, size + 3 * hop)
                rows, _ = self.analyze(samples, size, hop, top=1)
                self.assertEqual(len(rows), 4)
                for frame, row in enumerate(rows):
                    start = frame * hop
                    self.check_location(row, frame, k, size, hop)
                    self.check_level(row, direct_amplitude(samples[start:start + size], k))
                    self.assertLess(row["amplitude"], 0.53)

    def test_rising_and_falling_chirps(self):
        rate, size, hop = 8192, 256, 91
        for start_hz, slope in [(449, 2048), (2497, -2048)]:
            with self.subTest(slope=slope):
                times = (i / rate for i in range(rate))
                samples = [pcm(0.625 * math.sin(math.tau * (start_hz * t + slope * t * t / 2)))
                           for t in times]
                rows, _ = self.analyze(samples, size, hop, rate=rate, top=1)
                self.assertEqual(len(rows), 1 + (len(samples) - size) // hop)
                for frame, row in enumerate(rows):
                    start = frame * hop
                    center = (start + size / 2) / rate
                    true_bin = (start_hz + slope * center) * size / rate
                    self.assertLessEqual(abs(row["bin"] - true_bin), 0.5001)
                    self.check_location(row, frame, row["bin"], size, hop, rate)
                    window = samples[start:start + size]
                    self.check_level(row, direct_amplitude(window, row["bin"]))

    def test_endpoints_are_not_doubled_or_duplicated(self):
        size = 128
        # A pure endpoint creates an equally tall adjacent bin after
        # interior doubling. Keep the physical endpoint just once.
        for samples, k in [([-SCALE // 2] * size, 0),
                           ([SCALE // 2, -SCALE // 2] * (size // 2), size // 2)]:
            with self.subTest(bin=k):
                rows, bins = self.analyze(samples, size, size, full=True)
                self.assertEqual(len(rows), 1)
                self.check_location(rows[0], 0, k, size, size)
                self.check_level(rows[0], 0.5)
                self.check_level(bins[k], 0.5)
                self.check_level(bins[1 if k == 0 else k - 1], 0.5)

    def test_silence_has_no_peaks(self):
        rows, bins = self.analyze([0] * 96, 64, 16, full=True)
        self.assertEqual(rows, [])
        self.assertEqual(len(bins), 3 * 33)
        for row in bins:
            self.check_level(row, 0.0)

    def test_stereo_selection_and_mean(self):
        size = 256
        left, right = tone(size, 7, 0.625), tone(size, 28, 0.375)
        cases = [("1", [(7, 0.625)]), ("2", [(28, 0.375)]),
                 ("mix", [(7, 0.3125), (28, 0.1875)])]
        for channel, expected in cases:
            with self.subTest(channel=channel):
                rows, _ = self.analyze(left, size, size, right=right, channel=channel)
                self.assertEqual(len(rows), len(expected))
                for row, (k, level) in zip(rows, expected):
                    self.check_location(row, 0, k, size, size)
                    self.check_level(row, level, 1 / SCALE)
        rows, _ = self.analyze(left, size, size, right=[-s for s in left])
        self.assertEqual(rows, [])


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
