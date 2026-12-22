"""Check optional sub-bin estimates against analytically specified PCM tones."""

import math
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

if __package__:
    from .test_cli import COLUMNS, fmt, pcm, read_csv, wav
else:
    from test_cli import COLUMNS, fmt, pcm, read_csv, wav


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
BASE = COLUMNS + ["rank"]
EXTRA = ["estimated_hz", "estimated_amplitude", "estimated_dbfs"]


def tone(size, cycles, level, phase=0.0):
    return [round(32768 * level * math.cos(math.tau * cycles * j / size + phase))
            for j in range(size)]


class RefinementTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="sweepglass refinement ")
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.source = self.root / "input.wav"

    def invoke(self, *options, code=0):
        result = subprocess.run([str(BINARY), str(self.source), *map(str, options)],
                                cwd=self.root, capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, code, f"{result.args!r}\n{result.stderr}")
        if code:
            self.assertTrue(result.stderr.strip())

    def analyze(self, samples, size, rate, *options, top=1, refine=True, all_exports=False):
        self.source.write_bytes(wav(fmt(rate=rate), pcm(samples)))
        with tempfile.TemporaryDirectory(dir=self.root) as folder:
            out = Path(folder)
            peaks, image, bins = out / "peaks.csv", out / "image.png", out / "bins.csv"
            command = ["--fft", size, "--hop", size, "--peaks", peaks, "--top", top,
                       "--floor-db", -60, *options]
            if refine:
                command.append("--refine")
            if all_exports:
                command.extend(["--png", image, "--spectrum", bins])
            self.invoke(*command)
            header, rows = read_csv(peaks)
            self.assertEqual(header, BASE + EXTRA if refine else BASE)
            if all_exports:
                return rows, image.read_bytes(), bins.read_bytes()
            return rows

    def check_tone(self, row, cycles, level, size, rate):
        nearest = math.floor(cycles + 0.5)
        self.assertEqual(int(row["bin"]), nearest)
        self.assertEqual(float(row["frequency_hz"]), nearest * rate / size)
        estimate = float(row["estimated_hz"]) * size / rate
        amplitude = float(row["estimated_amplitude"])
        self.assertAlmostEqual(estimate, cycles, delta=0.003)
        self.assertAlmostEqual(amplitude, level, delta=level * 0.003)
        self.assertAlmostEqual(float(row["estimated_dbfs"]), 20 * math.log10(amplitude),
                               delta=1e-8)

    def test_isolated_fractional_tones(self):
        # Each phase starts a fresh, nonoverlapping frame. The truth is
        # specified before PCM rounding and independent of the estimator.
        phases = (0.0, 0.43, 1.57, 2.18)
        for size, rate, cycles, level in [
            (64, 8000, 3.25, 0.3125),
            (128, 11025, 60.75, 0.5),
            (256, 44100, 26.51, 0.72),
            (256, 48000, 38.49, 0.875),
            (512, 22050, 55.125, 0.625),
            (1024, 96000, 148.625, 0.92),
            (4096, 48000, 173.875, 0.375),
        ]:
            samples = [s for phase in phases for s in tone(size, cycles, level, phase)]
            rows = self.analyze(samples, size, rate)
            self.assertEqual(len(rows), len(phases))
            for frame, row in enumerate(rows):
                with self.subTest(size=size, rate=rate, cycles=cycles, phase=phases[frame]):
                    self.assertEqual(int(row["frame"]), frame)
                    self.check_tone(row, cycles, level, size, rate)

    def test_exact_centers_and_inclusive_guard_bins(self):
        size, rate = 128, 16000
        centers = [3, 32, 61]
        samples = [s for k in centers for s in tone(size, k, 0.5)]
        rows = self.analyze(samples, size, rate)
        self.assertEqual(len(rows), len(centers))
        for row, k in zip(rows, centers):
            self.check_tone(row, k, 0.5, size, rate)
        # Bin N/4 visits only the exactly representable levels 0, ±0.5.
        self.assertAlmostEqual(float(rows[1]["estimated_hz"]), 4000.0, delta=1e-9)
        self.assertAlmostEqual(float(rows[1]["estimated_amplitude"]), 0.5, delta=1e-10)

    def test_refinement_does_not_change_original_exports(self):
        size, rate = 256, 48000
        samples = [a + b for a, b in zip(tone(size, 17.375, 0.58), tone(size, 91.25, 0.31))]
        raw = self.analyze(samples, size, rate, top=2, refine=False, all_exports=True)
        refined = self.analyze(samples, size, rate, top=2, all_exports=True)
        self.assertEqual(len(raw[0]), 2)
        self.assertEqual(raw[0], [{key: r[key] for key in BASE} for r in refined[0]])
        self.assertEqual(raw[1:], refined[1:])
        self.assertTrue(all(row["estimated_hz"] for row in refined[0]))

    def test_one_bin_crop_uses_neighbors_outside_band(self):
        size, rate = 256, 8192
        samples = tone(size, 18.375, 0.625)
        full = self.analyze(samples, size, rate)
        cropped = self.analyze(samples, size, rate, "--min-hz", 576, "--max-hz", 576)
        self.assertEqual(cropped, full)
        self.assertEqual(len(cropped), 1)
        self.check_tone(cropped[0], 18.375, 0.625, size, rate)
        self.assertGreater(float(cropped[0]["estimated_hz"]), 576)

    def test_dc_nyquist_and_nearby_bins_are_blank(self):
        size, rate = 128, 44100
        centers = [0, 1, 2, 62, 63, 64]
        samples = [s for k in centers for s in tone(size, k, 0.625)]
        rows = self.analyze(samples, size, rate)
        self.assertEqual([int(r["bin"]) for r in rows], centers)
        for row in rows:
            self.assertEqual([row[key] for key in EXTRA], ["", "", ""])

    def test_padded_window_is_blank(self):
        samples = tone(128, 15.125, 0.5)[:-1]
        rows = self.analyze(samples, 128, 8000)
        self.assertEqual([r["bin"] for r in rows], ["15"])
        self.assertEqual([rows[0][key] for key in EXTRA], ["", "", ""])

    def test_broad_peak_is_blank(self):
        # At N=128 the centered impulse has constant interior magnitude
        # 4 * 0.75 / 128. Add a bin-32 tone of that same amplitude. Its
        # neighbors now reach 75% of the center on BOTH sides, unlike
        # a single Hann-windowed sinusoid. The raw peak remains unique.
        samples = [768, 0, -768, 0] * 32
        samples[64] += 24576
        rows = self.analyze(samples, 128, 8000)
        self.assertEqual([r["bin"] for r in rows], ["32"])
        self.assertAlmostEqual(float(rows[0]["amplitude"]), 0.046875, delta=1e-10)
        self.assertEqual([rows[0][key] for key in EXTRA], ["", "", ""])

    def test_refine_requires_peaks(self):
        self.source.write_bytes(wav(fmt(), pcm(tone(64, 5, 0.5))))
        for option in ("--png", "--spectrum"):
            with self.subTest(option=option):
                self.invoke(option, "output", "--refine", code=2)
                self.assertEqual(list(self.root.iterdir()), [self.source])


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
