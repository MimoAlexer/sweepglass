"""A dBFS value exported by the CLI must work as an inclusive --floor-db."""

import math
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

if __package__:
    from .test_cli import fmt, pcm, read_csv, read_rgb, wav
else:
    from test_cli import fmt, pcm, read_csv, read_rgb, wav


ROOT = Path(__file__).resolve().parents[1]
BINARY = ROOT / "sweepglass"


class ThresholdTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="sweepglass floor ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "tones.wav"

    def export(self, floor, *args):
        peaks = self.root / "peaks.csv"
        tracks = self.root / "tracks.csv"
        command = [BINARY, self.source, "--peaks", peaks, "--tracks", tracks,
                   "--floor-db", floor, "--quiet", "--force", *args]
        result = subprocess.run(list(map(str, command)), cwd=self.root, timeout=15,
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, f"{result.args!r}\n{result.stderr}")
        fields, found = read_csv(peaks)
        # Track associations can change with the threshold. The measured
        # columns and order must still agree with the peak table exactly.
        tracked = [{key: row[key] for key in fields} for row in read_csv(tracks)[1]]
        self.assertEqual(tracked, found)
        return found

    def check_boundary(self, rows, row, *args):
        text = row["dbfs"]
        db = float(text)
        self.assertTrue(-240 < db < 0)
        # Do not invert the log to set expectations. pow(10, db / 20) can
        # round to a different amplitude than the one used to print db.
        for label, threshold in (
            ("same", text),
            ("below", repr(math.nextafter(db, -math.inf))),
            ("above", repr(math.nextafter(db, math.inf))),
        ):
            with self.subTest(frame=row["frame"], bin=row["bin"], dbfs=db, floor=label):
                expected = [r for r in rows if float(r["dbfs"]) >= float(threshold)]
                actual = self.export(threshold, *args)
                self.assertEqual(row in actual, label != "above")
                self.assertEqual(actual, expected)

    def test_copy_demo_peak_levels_back_to_cli(self):
        self.source = ROOT / "examples" / "calls.wav"
        args = ("--fft", 1024, "--hop", 80, "--end-s", ".09", "--top", 2)
        rows = self.export("-72", *args)
        by_location = {(int(r["frame"]), int(r["bin"])): r for r in rows}
        for target in ((0, 48), (0, 144), (3, 144)):
            self.assertIn(target, by_location)
            self.check_boundary(rows, by_location[target], *args)

    def test_pcm32_from_one_lsb_to_almost_full_scale(self):
        # A quarter-rate sine is exactly representable at these PCM levels.
        levels = (1, 3, 137, (1 << 31) - 1)
        samples = [s for level in levels for s in [0, level, 0, -level] * 64]
        self.source.write_bytes(wav(fmt(32), pcm(samples, 32)))
        args = ("--fft", 256, "--hop", 256, "--top", 1)
        rows = self.export("-240", *args)
        self.assertEqual(len(rows), len(levels))
        for level, row in zip(levels, rows):
            self.assertEqual(row["bin"], "64")
            self.assertEqual(float(row["amplitude"]), level / (1 << 31))
            self.check_boundary(rows, row, *args)

    def test_full_scale_pixels_and_exact_png_metadata(self):
        self.source.write_bytes(wav(fmt(16), pcm([-32768] * 256, 16)))
        image = self.root / "scale.png"
        for level in ("-1e-16", "-8.797807599746584"):
            with self.subTest(level=level):
                self.export(level, "--fft", 256, "--png", image)
                pixels = read_rgb(self, image)
                self.assertEqual(pixels[-1][0], (255, 249, 211))
                self.assertEqual(pixels[0][0], (7, 12, 29))
                self.assertIn(f" | {level} to 0 dBFS |".encode(), image.read_bytes())

    def test_pcm32_weak_peak_near_minimum_floor(self):
        samples = [0] * 1024
        samples[512] = 1
        self.source.write_bytes(wav(fmt(32), pcm(samples, 32)))
        args = ("--fft", 1024, "--top", 1)
        rows = self.export("-240", *args)
        self.assertEqual(len(rows), 1)
        self.assertLess(float(rows[0]["dbfs"]), -230)
        self.check_boundary(rows, rows[0], *args)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
