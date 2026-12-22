"""Verify one-sided Welch spectra against independent direct quadrature."""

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
HEADER = ("bin,frequency_hz,bin_width_hz,frames,mean_power,psd_per_hz,"
          "psd_dbfs_hz,max_amplitude,max_frame,max_time_s").split(",")


def direct_frame(samples, size, rate, bins):
    """Direct periodogram in units per hertz, with an independent time-domain integral."""
    window = [math.sin(math.pi * j / size)**2 for j in range(size)]
    norm = math.fsum(w * w for w in window)
    gain = math.fsum(window)
    # Implicit trailing zeros leave both normalization factors unchanged.
    values = [x * w for x, w in zip(samples, window)]
    density, amplitude = {}, {}
    for k in bins:
        step = math.tau * k / size
        real = math.fsum(x * math.cos(step * j) for j, x in enumerate(values))
        imag = math.fsum(x * math.sin(step * j) for j, x in enumerate(values))
        copies = 1 if k in (0, size // 2) else 2
        density[k] = copies * (real * real + imag * imag) / (rate * norm)
        amplitude[k] = copies * math.hypot(real, imag) / gain
    return density, amplitude, math.fsum(x * x for x in values) / norm


def mean(values):
    return math.fsum(values) / len(values)


class PsdTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="sweepglass psd ")
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.source = self.root / "audio.wav"

    def invoke(self, *args):
        command = [BINARY, self.source, "--quiet", *args]
        result = subprocess.run(list(map(str, command)), cwd=self.root, timeout=20,
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, f"{result.args!r}\n{result.stderr}")

    def tables(self, options, last):
        with tempfile.TemporaryDirectory(dir=self.root) as folder:
            out = Path(folder)
            psd, spectrum, features = out / "power.csv", out / "all.csv", out / "frames.csv"
            self.invoke(*options, "--psd", psd)
            before = psd.read_bytes()
            other = ("--spectrum", spectrum, "--features", features)
            self.invoke(*options, *other)
            frame_tables = spectrum.read_bytes(), features.read_bytes()
            scale = ("--log-frequency",) if last else ()
            self.invoke(*options, "--psd", psd, *other, "--force", "--png", out / "small.png",
                        "--max-width", 2, "--max-height", 1, *scale, "--floor-db", -1,
                        "--peaks", out / "peaks.csv", "--refine", "--top", 1)
            self.assertEqual(psd.read_bytes(), before)
            self.assertEqual((spectrum.read_bytes(), features.read_bytes()), frame_tables)
            header, rows = read_csv(psd)
            self.assertEqual(header, HEADER)
            return rows, read_csv(spectrum)[1], read_csv(features)[1]

    def compare(self, samples, *, right=None, channel="mix", bits=16, rate=8192, size=64,
                hop=16, start=0, end=None, first=0, last=None):
        if end is None:
            end = len(samples)
        if last is None:
            last = size // 2
        if right is None:
            raw = samples
        else:
            self.assertEqual(len(samples), len(right))
            raw = [value for pair in zip(samples, right) for value in pair]
            if channel == "side":
                samples = [(a - b) / 2 for a, b in zip(samples, right)]
            elif channel in ("mix", "mid"):
                samples = [(a + b) / 2 for a, b in zip(samples, right)]
            elif channel == 2:
                samples = right
        self.source.write_bytes(wav(fmt(bits, 1 if right is None else 2, rate), pcm(raw, bits)))
        options = ["--fft", size, "--hop", hop, "--channel", channel,
                   "--start-sample", start, "--end-sample", end]
        width = rate / size
        if first or last != size // 2:
            options.extend(["--min-hz", first * width, "--max-hz", last * width])
        rows, spectrum, features = self.tables(options, last)

        bins = range(first, last + 1)
        starts = list(range(start, max(start + 1, end - size + 1), hop))
        count = len(starts)
        self.assertEqual([int(r["bin"]) for r in rows], list(bins))
        self.assertEqual(len(features), count)
        self.assertEqual(len(spectrum), count * len(bins))
        pcm_values = [s / (1 << (bits - 1)) for s in samples]
        frames = [direct_frame(pcm_values[j:min(j + size, end)], size, rate, bins) for j in starts]
        for row, k in zip(rows, bins):
            with self.subTest(bin=k):
                self.assertEqual(int(row["frames"]), count)
                self.assertEqual(float(row["frequency_hz"]), k * width)
                self.assertEqual(float(row["bin_width_hz"]), width)
                energy = float(row["mean_power"])
                density = float(row["psd_per_hz"])
                expected = mean([frame[0][k] for frame in frames])
                self.assertTrue(math.isclose(density, expected, rel_tol=1e-8, abs_tol=1e-28),
                                (density, expected))
                self.assertAlmostEqual(float(row["max_amplitude"]),
                                       max(frame[1][k] for frame in frames), delta=1e-11)

                # For theoretical zeros use the actual FFT residuals to
                # check log levels and tie order independently of DFT noise.
                values = [float(r["amplitude"]) for r in spectrum[k - first::len(bins)]]
                weight = 2 if k in (0, size // 2) else 1
                power = weight * mean([x * x for x in values]) / 3
                self.assertTrue(math.isclose(energy, power, rel_tol=1e-12), (energy, power))
                self.assertTrue(math.isclose(density, power / width, rel_tol=1e-12))
                if power == 0:
                    self.assertEqual(float(row["psd_dbfs_hz"]), -math.inf)
                else:
                    self.assertAlmostEqual(float(row["psd_dbfs_hz"]),
                                           10 * math.log10(power / width), delta=1e-9)
                best = values.index(max(values))
                self.assertEqual(float(row["max_amplitude"]), values[best])
                self.assertEqual(int(row["max_frame"]), best)
                self.assertAlmostEqual(float(row["max_time_s"]),
                                       (starts[best] + size / 2) / rate, delta=1e-12)

        integrated = math.fsum(float(r["psd_per_hz"]) * width for r in rows)
        feature_mean = mean([float(r["band_power"]) for r in features])
        self.assertTrue(math.isclose(integrated, feature_mean, rel_tol=1e-12))
        if first == 0 and last == size // 2:
            time_mean = mean([frame[2] for frame in frames])
            self.assertTrue(math.isclose(integrated, time_mean, rel_tol=1e-11, abs_tol=1e-28),
                            (integrated, time_mean))
        return rows

    def test_seeded_pcm_depths_and_window_overlaps(self):
        rng = random.Random(3702)
        for bits, size, hop, rate in [(8, 16, 16, 11025), (16, 32, 9, 44100),
                                      (24, 64, 16, 48000), (32, 128, 37, 96000)]:
            with self.subTest(bits=bits, size=size, hop=hop, rate=rate):
                scale = 1 << (bits - 1)
                data = [rng.randrange(-scale, scale) for _ in range(size + 6 * hop + 13)]
                self.compare(data, bits=bits, rate=rate, size=size, hop=hop, start=5, end=len(data) - 2)

    def test_dc_and_nyquist_keep_one_sided_endpoint_weight(self):
        samples = [0] * 64 + [-16384] * 128 + [8192, -8192] * 32
        rows = self.compare(samples, hop=64)
        for k, neighbor, level, copies, peak in [(0, 1, .5, 2, 1), (32, 31, .25, 1, 3)]:
            expected = level**2 * copies / 4
            self.assertAlmostEqual(float(rows[k]["mean_power"]), 2 * expected / 3, delta=1e-13)
            self.assertAlmostEqual(float(rows[neighbor]["mean_power"]), expected / 3, delta=1e-13)
            self.assertEqual(int(rows[k]["max_frame"]), peak)
            self.assertEqual(self.compare(samples, hop=64, first=k, last=k), [rows[k]])

    def test_earliest_maximum_and_ignored_tail(self):
        levels = [8192, 24576, 0, 24576, 4096]
        signal = [s for a in levels for s in [a, 0, -a, 0] * 16]
        samples = [32767] * 17 + signal + [-32768] * 91
        rows = self.compare(samples, start=17, end=17 + len(signal) + 11, hop=64)
        center = rows[16]
        self.assertEqual(int(center["max_frame"]), 1)
        self.assertAlmostEqual(float(center["max_amplitude"]), .75, delta=1e-14)
        self.assertEqual(float(center["max_time_s"]), (17 + 64 + 32) / 8192)
        self.assertAlmostEqual(float(center["mean_power"]),
                               mean([(a / 32768)**2 for a in levels]) / 3, delta=1e-13)

    def test_off_bin_tone_and_absolute_cropped_bin_numbers(self):
        samples = [round(24000 * math.sin(math.tau * 11.375 * j / 64 + .58)) for j in range(230)]
        full = self.compare(samples, hop=17, rate=8000)
        band = self.compare(samples, hop=17, rate=8000, first=10, last=13)
        self.assertEqual(band, full[10:14])
        self.assertEqual(max(band, key=lambda r: float(r["mean_power"]))["bin"], "11")

    def test_short_interval_and_silent_windows(self):
        samples = [-32768] * 13 + [5000, 18000, -3800, 1400, 25, -16000, 8000] + [32767] * 90
        short = self.compare(samples, start=13, end=20, hop=3)
        self.assertEqual(short[0]["frames"], "1")
        self.assertEqual(float(short[0]["max_time_s"]), (13 + 32) / 8192)
        for data, lo, hi in [(samples, 13, 14), ([0] * 200, 9, 182)]:
            rows = self.compare(data, start=lo, end=hi, hop=7)
            for row in rows:
                self.assertEqual(int(row["max_frame"]), 0)
                self.assertEqual(float(row["max_amplitude"]), 0.0)
                self.assertEqual(float(row["psd_dbfs_hz"]), -math.inf)

    def test_stereo_views_and_phase_cancellation(self):
        mid = [round(12000 * math.cos(math.tau * 5.25 * j / 64)) for j in range(187)]
        side = [round(6900 * math.sin(math.tau * 17.125 * j / 64)) for j in range(187)]
        left, right = [m + s for m, s in zip(mid, side)], [m - s for m, s in zip(mid, side)]
        for view, reference in [("mid", mid), ("mix", mid), ("side", side), (1, left), (2, right)]:
            with self.subTest(channel=view):
                expected = self.compare(reference, hop=23)
                self.assertEqual(self.compare(left, right=right, channel=view, hop=23), expected)
        canceled = self.compare(left, right=[-a for a in left])
        self.assertTrue(all(float(row["mean_power"]) == 0 for row in canceled))

    def test_density_scales_with_sample_rate(self):
        samples = [0] * 32 + [16384] + [0] * 31
        a, b = [self.compare(samples, rate=rate) for rate in (8000, 16000)]
        for low, high in zip(a, b):
            self.assertEqual(low["mean_power"], high["mean_power"])
            self.assertEqual(float(low["psd_per_hz"]), 2 * float(high["psd_per_hz"]))
            delta = float(low["psd_dbfs_hz"]) - float(high["psd_dbfs_hz"])
            self.assertAlmostEqual(delta, 10 * math.log10(2), delta=1e-10)

    def test_single_pcm32_count_below_display_floor(self):
        samples = [1, 0, -1, 0] * 16
        rows = self.compare(samples, bits=32, rate=96000)
        expected = (2.0 ** -31)**2 / (3 * 1500)
        self.assertTrue(math.isclose(float(rows[16]["psd_per_hz"]), expected, rel_tol=1e-12))
        self.assertLess(float(rows[16]["psd_dbfs_hz"]), -200)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
