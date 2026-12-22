"""Reconstruct reassigned spectrogram pixels using only the public spectrum CSV."""

import base64
from collections import defaultdict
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
import xml.etree.ElementTree as ET

if __package__:
    from .test_cli import read_rgb
    from .test_display_levels import color, spans, STOPS
else:
    from test_cli import read_rgb
    from test_display_levels import color, spans, STOPS


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
RATE = 8192
EXTRA = ("reassigned_offset_samples", "reassigned_time_s", "reassigned_hz")


def nearest(x):
    lower = math.floor(x)
    return lower + int(x - lower >= .5 - 1e-8)


def pixels(rows, m, n, hop, log, width, height, low, high):
    frames = int(rows[-1]["frame"]) + 1
    first = max(int(rows[0]["bin"]), int(log))
    last = int(rows[-1]["bin"])
    width = min(width, frames)
    height = min(height, last - first + 1)
    destinations = defaultdict(list)
    for y, bins in enumerate(spans(first, last, height, log)):
        for k in bins:
            destinations[k].append(y)
    levels = [[0.] * width for _ in range(height)]
    minimum = 10 ** (low / 20)
    for row in rows:
        if not first <= int(row["bin"]) <= last or not all(row[k] for k in EXTRA):
            continue
        a = float(row["amplitude"])
        if a < minimum:
            continue
        k = nearest(float(row["reassigned_hz"]) * n / RATE)
        if not first <= k <= last:
            continue
        u = float(row["reassigned_offset_samples"])
        frame = int(row["frame"]) + nearest((u - m / 2) / hop)
        x = max(0, min(frames - 1, frame)) * width // frames
        for y in destinations[k]:
            levels[y][x] = max(levels[y][x], a)
    return [[color(20 * math.log10(a) if a else -math.inf, low, high) for a in line]
            for line in levels]


class ReassignedPixelTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="sweepglass placed pixels ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / "recording.wav"
        self.png = self.root / "pixels.png"
        self.plot = self.root / "chart.svg"
        self.csv = self.root / "reassignment.csv"

    def check(self, samples, *, m=32, n=64, hop=9, width=1000, height=1000, log=False,
              band=None, floor=-75, low=-60, high=0, bits=16):
        start = 13
        data = [32000] * start + samples + [-32000] * m
        with wave.open(str(self.source), "wb") as file:
            file.setparams((1, bits // 8, RATE, len(data), "NONE", "pcm"))
            file.writeframes(struct.pack(f"<{len(data)}{'i' if bits == 32 else 'h'}", *data))
        base = [BINARY, self.source, "--force", "--quiet", "--fft", n, "--window", m,
                "--hop", hop, "--start-sample", start, "--end-sample", start + len(samples),
                "--floor-db", floor]
        if band:
            base.extend(["--min-hz", band[0] * RATE / n, "--max-hz", band[1] * RATE / n])
        display = ["--max-width", width, "--max-height", height, "--display-floor-db", low,
                   "--ceiling-db", high, "--reassign-image"]
        if log:
            display.append("--log-frequency")

        def run(*args):
            proc = subprocess.run(list(map(str, [*base, *args])), cwd=self.root,
                                  timeout=20, capture_output=True)
            self.assertEqual(proc.returncode, 0, f"{proc.args!r}\n{proc.stderr!r}")

        export = ("--reassign", "--spectrum", self.csv)
        run(*export)
        before = self.csv.read_bytes()
        with self.csv.open(encoding="ascii", newline="") as file:
            rows = list(csv.DictReader(file))
        expected = pixels(rows, m, n, hop, log, width, height, low, high)
        run(*display, "--png", self.png)
        actual = read_rgb(self, self.png)
        self.assertEqual(len(actual), len(expected))
        for y, (row, desired) in enumerate(zip(actual, expected)):
            self.assertEqual(row, desired, f"PNG row {y}")
        standalone = self.png.read_bytes()
        run(*display, "--plot", self.plot, "--png", self.png, *export)
        self.assertEqual(before, self.csv.read_bytes())
        self.assertEqual(standalone, self.png.read_bytes())
        image, = ET.parse(self.plot).findall(".//{*}image")
        href = image.attrib["{http://www.w3.org/1999/xlink}href"]
        self.assertEqual(base64.b64decode(href.split(",", 1)[1], validate=True), standalone)
        return actual, rows

    def test_clicks_snap_later_then_clamp_and_pool(self):
        x = [0] * 77
        for index, level in [(2, 24000), (22, -19500), (42, 6900), (74, 30000)]:
            x[index] = level
        image, _ = self.check(x, m=16, n=16, hop=4)
        # Centers are at 8, 12, ... 68. Clicks 22 and 42 are halfway between centers.
        for line in image:
            self.assertEqual([j for j, color_ in enumerate(line) if color_ != STOPS[0]],
                             [0, 4, 9, 15])
        self.check(x, m=16, n=16, hop=4, width=3, height=4, low=-54, high=-24)

    def test_frequency_half_bin_tolerance_from_two_impulses(self):
        # At k=1 this pair yields k' = 1 - 4r/(1+r²), r = second/first.
        # The small perturbation snaps to k=1. The larger one leaves the crop.
        a = 1 << 30
        for extra in (1, 4):
            with self.subTest(extra=extra):
                x = [0] * 16
                x[4], x[12] = a, math.ceil(a * (4 - math.sqrt(15))) + extra
                image, rows = self.check(x, m=16, n=32, hop=8, band=(1, 1), bits=32)
                distance = .5 - float(rows[0]["reassigned_hz"]) * 32 / RATE
                self.assertGreater(distance, 0)
                self.assertEqual(distance < 1e-8, extra == 1)
                self.assertEqual(image[0][0] == STOPS[0], extra == 4)

    def test_tone_source_and_destination_cropping(self):
        x = [round(24000 * math.cos(.41 + math.tau * 11.33 * i / 128)) for i in range(491)]
        for band in (None, (22, 22), (23, 23)):
            with self.subTest(band=band):
                image, _ = self.check(x, m=128, n=256, hop=37, band=band, low=-30, high=-6)
                active = [y for y, row in enumerate(image) if any(c != STOPS[0] for c in row)]
                self.assertEqual(active, [128 - 23] if not band else ([] if band[0] == 22 else [0]))

    def test_log_empty_rows_half_bin_midpoint_and_dc_omission(self):
        x = [round(21000 * math.cos(math.tau * 3 * i / 32)) for i in range(92)]
        image, _ = self.check(x, m=32, n=32, hop=15, log=True, height=11,
                              band=(1, 12), low=-35)
        # The empty middle log row has midpoint sqrt(.5 * 12.5) = 2.5 bins.
        self.assertNotEqual(image[5][0], STOPS[0])
        self.assertGreater(sum(row[0] != STOPS[0] for row in image), 1)
        quiet, _ = self.check([15000] * 94, n=32, log=True)
        self.assertTrue(all(c == STOPS[0] for row in quiet for c in row))

    def test_random_linear_and_log_pooled_crops(self):
        rng = random.Random(89487)
        x = [rng.randint(-23500, 23500) for _ in range(311)]
        for log, width, height, band in ((False, 1000, 1000, None), (False, 7, 1000, (3, 54)),
                                          (True, 1000, 1000, None), (True, 1000, 9, (1, 59)),
                                          (True, 5, 13, (2, 61)), (False, 1, 1, None)):
            with self.subTest(log=log, width=width, height=height):
                self.check(x, m=32, n=128, hop=9, width=width, height=height, log=log,
                           band=band, low=-32, high=-8)

    def test_blank_reassignments_stay_hidden_above_display_floor(self):
        x = [0, 3277, 0, -3277] * 24
        image, rows = self.check(x, n=32, floor=-12, low=-60, high=-6)
        self.assertGreater(max(float(row["dbfs"]) for row in rows), -60)
        self.assertTrue(all(not row["reassigned_hz"] for row in rows))
        self.assertTrue(all(c == STOPS[0] for row in image for c in row))

    def test_short_clip_and_silence(self):
        self.check([31000, -18000, 4100, 32767, -26330, 19400, 17000], m=32, n=128, log=True)
        image, _ = self.check([0] * 201, width=9, height=13)
        self.assertTrue(all(c == STOPS[0] for row in image for c in row))


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
