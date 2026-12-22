"""Validate logarithmic rendering independently of Sweepglass's image code."""

import base64
from collections import namedtuple
import csv
import io
import math
from pathlib import Path
import random
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET

if __package__:
    from .test_cli import fmt, pcm, read_rgb, wav
else:
    from test_cli import fmt, pcm, read_rgb, wav


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
SIZE, RATE = 128, 8192  # 64 Hz per bin
Export = namedtuple("Export", "pixels png spectrum peaks plot")


def rows(data):
    return csv.DictReader(io.StringIO(data.decode("utf-8")))


def mapped_pixels(linear, low, high, width, height):
    """Reconstruct a log raster from decoded linear colors and full CSV levels.

    Invert the requested scale into geometric bin boundaries for each row.
    Select colors by measured amplitude, without relying on RGB brightness.
    """
    levels = {(int(r["frame"]), int(r["bin"])): float(r["amplitude"])
              for r in rows(linear.spectrum)}
    frames = len(linear.pixels[0])
    ratio = (high + 0.5) / (low - 0.5)
    edges = [(low - 0.5) * ratio ** (j / height) for j in range(height + 1)]
    expected = []
    for left, right in zip(edges, edges[1:]):
        bins = [k for k in range(low, high + 1) if left <= k < right]
        if not bins:
            nearest = math.floor(math.sqrt(left * right) + 0.5)
            bins = [min(high, max(low, nearest))]
        row = []
        for x in range(width):
            times = range(math.ceil(x * frames / width), math.ceil((x + 1) * frames / width))
            frame, k = max(((t, b) for t in times for b in bins), key=levels.__getitem__)
            row.append(linear.pixels[high - k][frame])
        expected.append(row)
    return expected[::-1]  # PNG row zero is the highest frequency.


class LogFrequencyTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="sweepglass log frequency ")
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.source = self.root / "signal.wav"
        rng = random.Random(2056)
        self.write([rng.randrange(-26000, 26000) for _ in range(9 * SIZE)])

    def write(self, samples):
        self.source.write_bytes(wav(fmt(rate=RATE), pcm(samples)))

    def invoke(self, *args, code=0):
        cmd = [BINARY, self.source, "--fft", SIZE, "--hop", SIZE, "--floor-db", -72, *args]
        result = subprocess.run(list(map(str, cmd)), cwd=self.root, capture_output=True,
                                text=True, timeout=20)
        self.assertEqual(result.returncode, code, f"{result.args!r}\n{result.stderr}")
        if code:
            self.assertTrue(result.stderr.strip())

    def export(self, *args, raw=True, chart=False):
        with tempfile.TemporaryDirectory(dir=self.root) as folder:
            out = Path(folder)
            png, plot = out / "raw.png", out / "chart.svg"
            spectrum, peaks = out / "spectrum.csv", out / "peaks.csv"
            cmd = ["--spectrum", spectrum, "--peaks", peaks, "--refine", *args]
            if raw:
                cmd.extend(["--png", png])
            if chart:
                cmd.extend(["--plot", plot])
            self.invoke(*cmd)
            root = None
            if chart:
                root = ET.parse(plot).getroot()
                image = root.find(".//{*}image")
                href = image.get("{http://www.w3.org/1999/xlink}href", "")
                prefix = "data:image/png;base64,"
                self.assertTrue(href.startswith(prefix))
                data = base64.b64decode(href[len(prefix):], validate=True)
                if raw:
                    self.assertEqual(data, png.read_bytes())
                else:
                    png.write_bytes(data)
            return Export(read_rgb(self, png), png.read_bytes(), spectrum.read_bytes(),
                          peaks.read_bytes(), root)

    def check_axis(self, plot, low, high):
        label_nodes = list(plot.iterfind(".//{*}text"))
        self.assertTrue(any("log" in "".join(n.itertext()).lower() for n in label_nodes))
        image = plot.find(".//{*}image")
        left, height = float(image.get("x")), float(image.get("height"))
        ticks = {}
        for node in label_nodes:
            if float(node.get("x")) >= left:
                continue
            label = "".join(node.itertext()).replace(",", "").removesuffix("Hz").strip()
            try:
                ticks[float(label)] = float(node.get("y"))
            except ValueError:
                continue
        self.assertTrue(ticks and all(map(math.isfinite, ticks)))
        self.assertEqual((min(ticks), max(ticks)), (low * RATE / SIZE, high * RATE / SIZE))
        # Relative distances cancel the label's baseline offset.
        for hz, y in ticks.items():
            distance = math.log(hz / min(ticks)) / math.log((high + 0.5) / (low - 0.5))
            self.assertAlmostEqual(ticks[min(ticks)] - y, height * distance, delta=0.1)

    def test_all_log_rows_match_linear_reference(self):
        # The uncapped case has both empty and crowded log rows. The
        # cropped case pools uneven groups of times and frequencies.
        for band, low, high, limits, width, height in [
            ((), 1, 64, (), 9, 64),
            (("--min-hz", 145, "--max-hz", 3600), 3, 56,
             ("--max-width", 4, "--max-height", 19), 4, 19),
            (("--min-hz", 384, "--max-hz", 1344), 6, 21,
             ("--max-width", 3, "--max-height", 1), 3, 1),
            (("--min-hz", 1088, "--max-hz", 1728), 17, 27,
             ("--max-width", 40, "--max-height", 55), 9, 11),
        ]:
            with self.subTest(band=band, limits=limits):
                linear = self.export(*band)
                log = self.export(*band, *limits, "--log-frequency", chart=True)
                self.assertEqual(log.pixels, mapped_pixels(linear, low, high, width, height))
                self.assertEqual(log.spectrum, linear.spectrum)
                self.assertEqual(log.peaks, linear.peaks)
                self.check_axis(log.plot, low, high)

    def test_empty_row_exact_half_bin_midpoint(self):
        # The middle of eleven rows has geometric midpoint
        # sqrt(0.5 * 12.5) = 2.5. Even if exp(log(25) / 2) rounds
        # slightly below five, that exact tie must select bin 3.
        self.write([round(24576 * math.cos(math.tau * 3 * j / SIZE)) for j in range(SIZE)])
        band = ("--min-hz", 64, "--max-hz", 768)
        linear = self.export(*band)
        log = self.export(*band, "--log-frequency", "--max-height", 11)
        self.assertNotEqual(linear.pixels[12 - 2], linear.pixels[12 - 3])
        self.assertEqual(log.pixels[5], linear.pixels[12 - 3])

    def test_tones_and_dc_in_csv(self):
        centers = [2, 4, 8, 16, 32, 57]
        samples = [16384] * SIZE
        for k in centers:
            samples.extend(round(24576 * math.cos(math.tau * k * j / SIZE)) for j in range(SIZE))
        self.write(samples)
        linear = self.export()
        log = self.export("--log-frequency")
        self.assertEqual(log.spectrum, linear.spectrum)
        self.assertEqual(log.peaks, linear.peaks)
        self.assertEqual(next(rows(log.spectrum))["bin"], "0")
        self.assertEqual([int(r["bin"]) for r in rows(log.peaks)], [0] + centers)
        self.assertEqual(len(log.pixels), 64)
        positions = []
        for frame, k in enumerate(centers, 1):
            y = 63 - math.floor(64 * math.log(2 * k) / math.log(129))
            positions.append(y)
            self.assertEqual(log.pixels[y][frame], linear.pixels[64 - k][frame])
            self.assertEqual(sum(log.pixels[y][frame]), max(sum(row[frame]) for row in log.pixels))
        self.assertTrue(all(a > b for a, b in zip(positions, positions[1:])))

    def test_single_positive_bin_and_plot_only(self):
        for band, k in [(("--max-hz", 64), 1), (("--min-hz", 320, "--max-hz", 320), 5)]:
            with self.subTest(band=band):
                linear = self.export(*band)
                log = self.export(*band, "--log-frequency", "--max-height", 20)
                plot = self.export(*band, "--log-frequency", "--max-height", 20,
                                   raw=False, chart=True)
                self.assertEqual(log.pixels, [linear.pixels[0]])
                self.assertEqual(plot.png, log.png)
                self.assertEqual(plot.spectrum, linear.spectrum)
                self.assertEqual(plot.peaks, linear.peaks)
                self.check_axis(plot.plot, k, k)

    def test_log_frequency_requires_image_and_positive_bin(self):
        for args in [("--peaks", "peaks.csv"), ("--spectrum", "bins.csv"),
                     ("--png", "map.png", "--max-hz", 0, "--peaks", "peaks.csv"),
                     ("--plot", "plot.svg", "--max-hz", "63.99"),
                     ("--png", "map.png", "--log-frequency")]:
            with self.subTest(args=args):
                self.invoke("--log-frequency", *args, code=2)
                self.assertEqual(list(self.root.iterdir()), [self.source])


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
