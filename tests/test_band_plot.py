"""Check SVG octave-band data and pixel geometry against the independent CSV export."""

import csv
import math
from pathlib import Path
import random
import subprocess
import sys
import tempfile
import unittest
import wave
import xml.etree.ElementTree as ET


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
SVG = "{http://www.w3.org/2000/svg}"


def level(power):
    return 10 * math.log10(power) if power else -math.inf


def ordinate(power, floor):
    # Interpolate upward from the chart baseline, clipping the displayed range.
    fraction = (level(power) - floor) / (-floor)
    return 636 - 468 * min(1.0, max(0.0, fraction))


class BandPlotTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="sweepglass band chart ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / "synthetic & stereo.wav"
        self.table = self.root / "octaves.csv"
        self.chart = self.root / "octaves.svg"

    def write(self, samples, *, rate=8000, bits=16, right=None):
        values = samples
        if right is not None:
            self.assertEqual(len(samples), len(right))
            values = (v for pair in zip(samples, right) for v in pair)
        with wave.open(str(self.source), "wb") as file:
            file.setparams((1 if right is None else 2, bits // 8, rate, len(samples), "NONE", "not compressed"))
            file.writeframes(b"".join(v.to_bytes(bits // 8, "little", signed=True) for v in values))

    def invoke(self, *args):
        command = [BINARY, self.source, "--quiet", "--force", *args]
        result = subprocess.run(list(map(str, command)), cwd=self.root, timeout=30, capture_output=True)
        self.assertEqual(result.returncode, 0, f"{result.args!r}\n{result.stderr!r}")

    def pixel(self, observed, expected):
        self.assertAlmostEqual(float(observed), expected, delta=0.002)

    def check(self, *args, divisions=None, floor=None):
        controls = list(args)
        if divisions is not None:
            controls.extend(["--bands-per-octave", divisions])
        else:
            divisions = 3
        if floor is not None:
            controls.extend(["--floor-db", floor])
        else:
            floor = -90
        self.invoke("--bands", self.table, *controls)
        original = self.table.read_bytes()
        with self.table.open(encoding="ascii", newline="") as stream:
            rows = list(csv.DictReader(stream))
        self.assertTrue(rows)
        self.invoke("--band-plot", self.chart, *controls)
        plotted = self.chart.read_bytes()
        self.invoke(*controls, "--bands", self.table, "--band-plot", self.chart)
        self.assertEqual(self.table.read_bytes(), original)
        self.assertTrue(self.chart.read_bytes() == plotted, "companion CSV changed the SVG")
        svg = ET.fromstring(plotted)
        self.assertEqual(svg.tag, SVG + "svg")
        self.assertEqual((float(svg.attrib["width"]), float(svg.attrib["height"])), (1440, 780))
        region, = svg.findall(f".//{SVG}g[@id='bands']")
        self.assertEqual(int(region.attrib["data-divisions"]), divisions)
        self.assertEqual(float(region.attrib["data-floor-db"]), float(floor))
        self.assertEqual(int(region.attrib["data-frames"]), int(rows[0]["frames"]))
        groups = region.findall(f".//{SVG}g[@class='band']")
        self.assertEqual(len(groups), len(rows))
        self.assertEqual([g.get("data-index") for g in groups], [r["band_index"] or "dc" for r in rows])
        positive = [int(r["band_index"]) for r in rows if r["band_index"]]
        dc = len(positive) < len(rows)
        left = 221 if dc else 125
        if positive:
            first = min(positive)
            pitch = (1277 - left) / (max(positive) - first + 1)

        for group, row in zip(groups, rows):
            for key in ("first_bin", "last_bin", "max_frame"):
                self.assertEqual(int(group.attrib["data-" + key.replace("_", "-")]), int(row[key]))
            for key in ("center_hz", "mean_power", "max_power", "max_time_s"):
                observed = float(group.attrib["data-" + key.replace("_", "-")])
                self.assertTrue(math.isclose(observed, float(row[key]), rel_tol=2e-10, abs_tol=1e-30),
                                (row["band_index"], key, observed, row[key]))
            if row["band_index"]:
                x = left + (int(row["band_index"]) - first + 0.5) * pitch
            else:
                x = 161 if positive else 701
            mean, maximum = float(row["mean_power"]), float(row["max_power"])
            y = ordinate(mean, float(floor))
            bar, = group.findall(f"{SVG}rect[@class='mean']")
            width = float(bar.attrib["width"])
            self.assertTrue(math.isfinite(width) and width > 0)
            self.pixel(float(bar.attrib["x"]) + width / 2, x)
            self.pixel(bar.attrib["y"], y)
            self.pixel(bar.attrib["height"], 636 - y)
            lines = group.findall(f"{SVG}line[@class='maximum']")
            self.assertEqual(len(lines), int(level(maximum) > float(floor)), row)
            if lines:
                line = lines[0].attrib
                x1, x2 = float(line["x1"]), float(line["x2"])
                self.assertLess(x1, x2)
                self.pixel((x1 + x2) / 2, x)
                self.pixel(line["y1"], ordinate(maximum, float(floor)))
                self.pixel(line["y2"], ordinate(maximum, float(floor)))
        return rows, groups

    def test_default_and_explicit_thirds(self):
        rng = random.Random(119)
        self.write([rng.randrange(-29000, 29000) for _ in range(5300)], rate=44100)
        rows, _ = self.check()
        self.assertEqual(rows[0]["band_index"], "")
        self.assertEqual(int(rows[0]["frames"]), 7)
        explicit, _ = self.check(divisions=3, floor=-90)
        self.assertEqual(rows, explicit)

    def test_all_divisions_overlapping_padded_stereo_crop(self):
        rng = random.Random(117)
        a, b = [[rng.randrange(-18000, 18000) for _ in range(522)] for _ in range(2)]
        self.write(a, right=b, rate=48000)
        for d in (1, 3, 6, 12, 24):
            with self.subTest(divisions=d):
                rows, _ = self.check("--window", 64, "--fft", 256, "--hop", 17, "--channel", "side",
                                     "--start-sample", 13, "--end-sample", 487, "--min-hz", 480,
                                     "--max-hz", 16250, divisions=d, floor=-42.75)
                self.assertEqual((int(rows[0]["first_bin"]), int(rows[-1]["last_bin"])), (3, 86))
                self.assertEqual(int(rows[0]["frames"]), 25)
                self.assertTrue(all(r["band_index"] for r in rows))

    def test_sparse_positive_indices_with_and_without_dc(self):
        self.write(([0] * 8 + [21000] + [0] * 7) * 5, rate=8192)
        for low in (0, 512):
            with self.subTest(min_hz=low):
                rows, _ = self.check("--fft", 16, "--hop", 16, "--min-hz", low, divisions=24)
                indices = [int(row["band_index"]) for row in rows if row["band_index"]]
                self.assertEqual(len(indices), 8)
                self.assertEqual(indices[1] - indices[0], 24)
                self.assertEqual(len(rows), 9 if low == 0 else 8)

    def test_dc_only_one_positive_nyquist_and_dc_plus_one(self):
        self.write(([0] * 32 + [-25000] + [0] * 31) * 3, rate=8192)
        for lower, upper, count in ((0, 0, 1), (1024, 1024, 1), (4096, 4096, 1), (0, 128, 2)):
            with self.subTest(lower=lower, upper=upper):
                rows, _ = self.check("--fft", 64, "--hop", 64, "--min-hz", lower, "--max-hz", upper)
                self.assertEqual(len(rows), count)
        # A multi-bin crop can occupy just one non-DC octave.
        rows, _ = self.check("--fft", 128, "--min-hz", 900, "--max-hz", 1260, divisions=1)
        self.assertEqual(len(rows), 1)
        self.assertGreater(int(rows[0]["bins"]), 1)

    def test_short_clip_and_silent_or_zero_weight_data(self):
        self.write([32000] * 11 + [1900, 351, -1088, -7700, 201, 11, 3420] + [-26000] * 64)
        for length in (1, 7):
            with self.subTest(length=length):
                rows, _ = self.check("--fft", 512, "--window", 64, "--hop", 7,
                                     "--start-sample", 11, "--end-sample", 11 + length,
                                     divisions=12, floor=-120)
                self.assertTrue(all(r["frames"] == "1" for r in rows))
                self.assertTrue(all(float(r["max_time_s"]) == 43 / 8000 for r in rows))
                self.assertEqual(any(float(r["max_power"]) for r in rows), length > 1)
        self.write([0] * 400)
        rows, groups = self.check("--fft", 128, divisions=6)
        self.assertTrue(all(float(r["mean_power"]) == 0 for r in rows))
        for g in groups:
            self.assertEqual(float(g.find(f"{SVG}rect[@class='mean']").get("height")), 0)
            self.assertIsNone(g.find(f"{SVG}line[@class='maximum']"))

    def test_mean_below_floor_but_one_loud_frame_above_it(self):
        # At 2000 Hz a half-scale tone has -10.79 dBFS bin power.
        # Fifteen silent frames bring its mean down to -22.83 dBFS.
        self.write([0] * (9 * 32) + [16384, 0, -16384, 0] * 8 + [0] * (6 * 32))
        selection = ("--fft", 32, "--hop", 32, "--min-hz", 2000, "--max-hz", 2000)
        prior = None
        for floor, bar_visible, line_visible in ((-40, True, True), (-16, False, True), (-8, False, False)):
            with self.subTest(floor=floor):
                rows, groups = self.check(*selection, floor=floor)
                self.assertEqual(int(rows[0]["max_frame"]), 9)
                if prior is not None:
                    self.assertEqual(rows, prior)
                prior = rows
                bar = groups[0].find(f"{SVG}rect[@class='mean']")
                line = groups[0].find(f"{SVG}line[@class='maximum']")
                self.assertEqual(float(bar.attrib["height"]) > 0, bar_visible)
                self.assertEqual(line is not None, line_visible)

    def test_lowest_floor_reveals_one_pcm32_count(self):
        self.write([0] * 32 + [1] + [0] * 31, bits=32)
        plain, _ = self.check("--fft", 64, "--window", 64)
        quiet, groups = self.check("--fft", 64, "--window", 64, floor=-240)
        self.assertEqual(plain, quiet)
        self.assertTrue(all(-240 < float(r["rms_dbfs"]) < -180 for r in quiet))
        for group in groups:
            self.assertGreater(float(group.find(f"{SVG}rect[@class='mean']").get("height")), 0)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
