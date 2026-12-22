"""Offline checks of annotated SVGs and the PNG data they carry."""

import base64
import math
from pathlib import Path
import random
import re
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET

if __package__:
    from .test_cli import fmt, pcm, read_csv, read_rgb, wav
else:
    from test_cli import fmt, pcm, read_csv, read_rgb, wav


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
SVG = "{http://www.w3.org/2000/svg}"
HREF = "{http://www.w3.org/1999/xlink}href"
PREFIX = "data:image/png;base64,"
ZOOM = ("--start-s", ".21875", "--end-s", ".78125", "--min-hz", 78.9,
        "--max-hz", 371.1, "--channel", 2, "--floor-db", -73)


class PlotTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="sweepglass plot ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "private_sound_7jv & <clip>.wav"
        self.plot = self.root / "chart.svg"
        self.png = self.root / "raw.png"
        self.csv = self.root / "bins.csv"
        # Left channel is silent. Right channel is a tone at bin 11, 176 Hz.
        samples = []
        for i in range(1024):
            samples.extend((0, round(22000 * math.cos(math.tau * 11 * i / 64))))
        self.source.write_bytes(wav(fmt(16, 2, rate=1024), pcm(samples)))

    def invoke(self, *options, code=0):
        command = [BINARY, self.source, "--quiet", "--fft", 64, "--hop", 32, *options]
        result = subprocess.run(list(map(str, command)), cwd=self.root, capture_output=True,
                                text=True, timeout=20)
        self.assertEqual(result.returncode, code, f"{result.args!r}\n{result.stderr}")
        self.assertEqual(result.stdout, "")
        self.assertEqual(bool(result.stderr), bool(code), result.stderr)

    def check_document(self):
        data = self.plot.read_text(encoding="utf-8")
        self.assertNotRegex(data.lower(), r"<!doctype|<!entity|<\?xml-stylesheet|@import")
        root = ET.fromstring(data)
        self.assertEqual(root.tag, SVG + "svg")
        self.assertEqual(root.get("viewBox"), "0 0 1440 840")
        for name in ("title", "desc"):
            node = root.find(SVG + name)
            self.assertIsNotNone(node)
            self.assertTrue("".join(node.itertext()).strip())
        images = list(root.iter(SVG + "image"))
        self.assertEqual(len(images), 1)
        image = images[0]
        href = image.get(HREF, "")
        self.assertTrue(href.startswith(PREFIX))
        payload = "".join(href[len(PREFIX):].split())
        png = base64.b64decode(payload, validate=True)
        self.assertEqual(payload, base64.b64encode(png).decode("ascii"))
        for private in (self.root.name, "private_sound_7jv"):
            self.assertNotIn(private, data)
            self.assertNotIn(private.encode(), png)

        # Local gradient and clip references are fine. No resource can depend
        # on a file, remote address or script when this SVG is viewed offline.
        ids = {"#" + node.attrib["id"] for node in root.iter() if "id" in node.attrib}
        for node in root.iter():
            tag = node.tag.rsplit("}", 1)[-1].lower()
            self.assertNotIn(tag, {"script", "foreignobject", "animate", "animatetransform",
                                   "animatemotion", "set", "audio", "video"})
            for key, value in node.attrib.items():
                local = key.rsplit("}", 1)[-1].lower()
                self.assertFalse(local.startswith("on"), key)
                if node is image and key == HREF:
                    continue
                if local in ("href", "src", "base"):
                    self.assertIn(value, ids)
        for ref in re.findall(r"url\(([^)]*)\)", data, re.IGNORECASE):
            self.assertIn(ref.strip(" \t\n'\""), ids)

        labels = ["".join(n.itertext()).strip() for n in root.iter(SVG + "text")]
        for label in ("Time (s)", "Frequency (Hz)", "dBFS"):
            self.assertTrue(any(label in text for text in labels), (label, labels))
        # Also parse the PNG and validate all chunk CRCs, even in plot-only runs.
        decoded = self.root / "decoded.png"
        decoded.write_bytes(png)
        pixels = read_rgb(self, decoded)
        decoded.unlink()
        return png, pixels, labels

    def assert_ticks(self, labels, *values):
        ticks = []
        for label in labels:
            text = label.replace("−", "-").replace(",", "")
            text = re.sub(r"\s*(Hz|dBFS|s)$", "", text)
            try:
                ticks.append(float(text))
            except ValueError:
                continue
        self.assertTrue(all(map(math.isfinite, ticks)))
        for value in values:
            self.assertTrue(any(abs(tick - value) <= 1e-6 for tick in ticks), (value, labels))

    def test_standalone_document_and_renamed_input(self):
        self.invoke("--plot", self.plot)
        self.assertEqual(set(self.root.iterdir()), {self.source, self.plot})
        _, pixels, _ = self.check_document()
        self.assertEqual((len(pixels), len(pixels[0])), (33, 31))
        original = self.plot.read_bytes()
        self.source = self.source.rename(self.root / "another name.wav")
        self.invoke("--plot", self.plot, "--force")
        self.assertEqual(self.plot.read_bytes(), original)

    def test_zoomed_plot_matches_png_and_csv_frame_centers(self):
        self.invoke(*ZOOM, "--plot", self.plot, "--png", self.png, "--spectrum", self.csv)
        embedded, pixels, labels = self.check_document()
        self.assertEqual(embedded, self.png.read_bytes())
        # Samples [224, 800) yield 17 window centers from 0.25 to 0.75 s.
        # The off-grid frequency limits resolve to bins 5..23, 80..368 Hz.
        self.assertEqual((len(pixels), len(pixels[0])), (19, 17))
        self.assertEqual(max(range(19), key=lambda y: sum(pixels[y][0])), 23 - 11)
        _, rows = read_csv(self.csv)
        self.assertEqual(len(rows), 17 * 19)
        endpoints = [float(row[field]) for field in ("time_s", "frequency_hz")
                     for row in (rows[0], rows[-1])]
        self.assertEqual(endpoints, [.25, .75, 80, 368])
        self.assert_ticks(labels, *endpoints, -73, 0)

    def test_tick_positions_match_selected_cell_centers(self):
        self.invoke(*ZOOM, "--plot", self.plot)
        root = ET.parse(self.plot).getroot()
        image = root.find(".//" + SVG + "image")
        x, y, width, height = (float(image.get(key)) for key in ("x", "y", "width", "height"))
        self.assertGreater(width, 0)
        self.assertGreater(height, 0)
        self.assertLessEqual(x + width, 1440)
        self.assertLessEqual(y + height, 840)
        positions = {}
        for node in root.iter(SVG + "text"):
            try:
                value = float("".join(node.itertext()))
            except ValueError:
                continue
            positions[value] = float(node.get("x")), float(node.get("y"))
        # Use the exported rectangle, not fixed margins or a fixed axis baseline.
        for time, index in ((.25, 0), (.75, 16)):
            px, py = positions[time]
            self.assertGreater(py, y + height)
            self.assertAlmostEqual(px, x + (index + .5) * width / 17, delta=.01)
        for hz, index in ((80, 0), (368, 18)):
            px, py = positions[hz]
            self.assertLess(px, x)
            # Allow for the offset from text baseline to visual center.
            self.assertAlmostEqual(py, y + height - (index + .5) * height / 19, delta=10)
        self.assertAlmostEqual(positions[80][1] - positions[368][1], 18 * height / 19, delta=.1)

    def test_pooling_keeps_full_axis_ranges(self):
        args = (*ZOOM, "--max-width", 5, "--max-height", 6)
        self.invoke(*args, "--plot", self.plot)
        original, pixels, labels = self.check_document()
        self.assertEqual((len(pixels), len(pixels[0])), (6, 5))
        self.assert_ticks(labels, .25, .75, 80, 368)
        self.invoke(*args, "--force", "--plot", self.plot, "--png", self.png)
        self.assertEqual(original, self.png.read_bytes())
        self.assertEqual(self.check_document()[0], original)

    def test_one_bin_one_frame(self):
        self.invoke("--start-s", ".46875", "--end-s", ".53125",
                    "--min-hz", 176, "--max-hz", 176, "--plot", self.plot)
        _, pixels, labels = self.check_document()
        self.assertEqual((len(pixels), len(pixels[0])), (1, 1))
        self.assert_ticks(labels, .5, 176)
        self.assertNotRegex(self.plot.read_text(encoding="utf-8").lower(), r"\b(?:nan|[+-]?inf(?:inity)?)\b")

    def test_base64_tail_lengths_and_silent_channel(self):
        # Vary the floor by a printed digit at a time. On silent channel 1
        # this changes the metadata length while the compressed pixels stay fixed.
        residues = set()
        for floor in (-8, -80, -180):
            self.invoke("--plot", self.plot, "--png", self.png,
                        "--floor-db", floor, "--channel", 1, "--force")
            embedded, pixels, _ = self.check_document()
            self.assertEqual(embedded, self.png.read_bytes())
            self.assertEqual(len({color for row in pixels for color in row}), 1)
            residues.add(len(embedded) % 3)
        self.assertEqual(residues, {0, 1, 2})

    def test_streamed_base64_blocks(self):
        # An 8 KiB noise clip produces more than one encoder output buffer.
        noise = random.Random(779).randbytes(8192)
        self.source.write_bytes(wav(fmt(8, rate=8000), pcm((v - 128 for v in noise), 8)))
        self.invoke("--png", self.png, "--plot", self.plot)
        embedded, pixels, _ = self.check_document()
        self.assertGreater(len(embedded), 4096)
        self.assertEqual(embedded, self.png.read_bytes())
        self.assertEqual((len(pixels), len(pixels[0])), (33, 255))

    def test_existing_and_aliased_targets(self):
        source = self.source.read_bytes()
        self.invoke("--plot", self.source, "--force", code=1)
        self.assertEqual(self.source.read_bytes(), source)
        for other in ("--png", "--peaks", "--spectrum"):
            with self.subTest(other=other):
                self.invoke("--plot", self.plot, other, "./chart.svg", "--force", code=1)
                self.assertEqual(set(self.root.iterdir()), {self.source})
        self.plot.write_bytes(b"previous chart")
        self.invoke("--plot", self.plot, "--png", self.png, code=1)
        self.assertEqual(self.plot.read_bytes(), b"previous chart")
        self.assertEqual(set(self.root.iterdir()), {self.source, self.plot})

    def test_tiny_color_range_has_distinct_db_ticks(self):
        for floor in (-1e-15, -1e-100, -1e-300):
            with self.subTest(floor=floor):
                self.invoke("--plot", self.plot, "--floor-db", floor, "--force")
                _, _, labels = self.check_document()
                values = [float(text) for text in labels if text.startswith("-")]
                self.assertEqual(len(set(values)), 6)
                self.assertTrue(all(x < 0 for x in values))
                self.assertEqual(min(values), floor)

    def test_invalid_plot_arguments(self):
        for args in (("--plot",), ("--plot", self.plot, "--plot", self.png),
                     ("--plot", self.plot, "--max-width", 0)):
            with self.subTest(args=args):
                self.invoke(*args, code=2)
                self.assertEqual(set(self.root.iterdir()), {self.source})


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
