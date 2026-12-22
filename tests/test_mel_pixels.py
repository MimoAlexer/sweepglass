"""Rebuild mel image pixels and SVG frequency ticks from an independent CSV."""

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
    from .test_cli import read_csv, read_rgb
    from .test_display_levels import color, palette
    from .test_loudness_oracle import wav
    from .test_mel_oracle import filters, projected
else:
    from test_cli import read_csv, read_rgb
    from test_display_levels import color, palette
    from test_loudness_oracle import wav
    from test_mel_oracle import filters, projected


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"


def raster(rows, width, height, low, high):
    frames = int(rows[-1]["frame"]) + 1
    bands = int(rows[-1]["band"]) + 1
    w, h = min(frames, width), min(bands, height)
    levels = [[-math.inf] * w for _ in range(h)]
    for row in rows:
        x = int(row["frame"]) * w // frames
        y = h - 1 - int(row["band"]) * h // bands
        levels[y][x] = max(levels[y][x], float(row["rms_dbfs"]))
    return [[color(db, low, high) for db in line] for line in levels]


def ticks(bands):
    if bands == 1:
        return [0]
    parts = min(8, bands-1)
    selected = [0]
    for i in range(1, parts):
        index = (2*i*(bands-1) + parts) // (2*parts)
        distance = min(index-selected[-1], bands-1-index)
        if 200 * distance > 13 * bands:
            selected.append(index)
    return selected + [bands-1]


class MelPixelTests(unittest.TestCase):
    def chart(self, path, png, rows):
        root = ET.parse(path)
        image, = root.findall(".//{*}image")
        href = image.attrib["{http://www.w3.org/1999/xlink}href"]
        head, encoded = href.split(",", 1)
        self.assertEqual(head, "data:image/png;base64")
        self.assertEqual(base64.b64decode(encoded, validate=True), png)
        centers = [float(row["center_hz"]) for row in rows if row["frame"] == "0"]
        bands = len(centers)
        indices = ticks(bands)
        labels = sorted(((float(t.attrib["y"])-5, float(t.text))
                         for t in root.findall(".//{*}text") if float(t.get("x", -1)) == 110),
                        reverse=True)
        self.assertEqual(len(labels), len(indices))
        self.assertEqual(len(set(hz for _, hz in labels)), len(indices))
        marks = []
        for node in root.findall(".//{*}path"):
            mark = re.fullmatch(r"M118(?:\.0+)? ([\d.]+) L125(?:\.0+)? ([\d.]+)", node.get("d", ""))
            if mark:
                self.assertEqual(float(mark[1]), float(mark[2]))
                marks.append(float(mark[1]))
        self.assertEqual(len(marks), len(indices))
        groups = root.findall(".//{*}g[@data-band]")
        by_index = {int(g.attrib["data-band"]): float(g.attrib["data-center-hz"]) for g in groups}
        self.assertEqual(len(groups), len(indices))
        self.assertEqual(by_index, {i: centers[i] for i in indices})
        for i, (baseline, hz), y in zip(indices, labels, sorted(marks, reverse=True)):
            want = 702 - 552 * (i + .5) / bands
            self.assertAlmostEqual(y, want, delta=.001)
            self.assertAlmostEqual(baseline, want, delta=.001)
            self.assertIn(hz, {float(format(centers[i], f".{digits}g")) for digits in (5, 6, 7)})

    def check(self, x, m, n, hop, bands=None, *, rate=11003, first=0, last=None,
              peak=None, floor=None, ceiling=None, width=512, height=256, ordinary=False):
        tmp = tempfile.TemporaryDirectory(prefix="sweepglass mel image ")
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        source = root / "audio.wav"
        selected = [.75] * 43 + x + [-.75] * 29
        source.write_bytes(wav([selected, [-v for v in selected]], rate, True))
        args = [BINARY, source, "--quiet", "--allow-float", "--channel", "side",
                "--start-sample", 43, "--end-sample", 43+len(x),
                "--fft", n, "--window", m, "--hop", hop]
        if first:
            args += ["--min-hz", (first-.25)*rate/n]
        if last is not None:
            args += ["--max-hz", (last+.25)*rate/n]
        if bands is not None:
            args += ["--mel-bands", bands]

        def run(*opts):
            cmd = list(map(str, [*args, *opts]))
            proc = subprocess.run(cmd, cwd=root, capture_output=True, timeout=20)
            self.assertEqual(proc.returncode, 0, f"{cmd!r}\n{proc.stderr!r}")

        run("--mel", "before.csv")
        rows = read_csv(root / "before.csv")[1]
        args += ["--max-width", width, "--max-height", height]
        for flag, value in (("--floor-db", peak), ("--display-floor-db", floor),
                            ("--ceiling-db", ceiling)):
            if value is not None:
                args += [flag, value]
        run("--mel-png", "plain.png")
        run("--mel-plot", "plain.svg")
        controls = (["--png", "ordinary.png", "--plot", "ordinary.svg",
                     "--log-frequency", "--reassign-image"] if ordinary else [])
        run("--mel", "after.csv", "--mel-plot", "both.svg", "--mel-png", "both.png", *controls)
        self.assertEqual((root / "before.csv").read_bytes(), (root / "after.csv").read_bytes())
        png = (root / "plain.png").read_bytes()
        self.assertEqual(png, (root / "both.png").read_bytes())
        for name in ("plain.svg", "both.svg"):
            self.chart(root / name, png, rows)
        low = floor if floor is not None else (-90 if peak is None else peak)
        high = 0 if ceiling is None else ceiling
        expected = raster(rows, width, height, low, high)
        pixels = read_rgb(self, root / "plain.png")
        self.assertEqual(pixels, expected)
        return pixels

    def test_all_palette_entries_from_one_band(self):
        impulse = [0.] * 8 + [1.] + [0.] * 7
        rate = 8192
        power = projected(impulse, 16, 16)
        _, _, _, taps = next(filters(rate, 16, 0, 8, 1))
        calibration = 10 * math.log10(math.fsum(power[k]*w for k, w in taps))
        x = []
        for i in range(256):
            amplitude = 10**(((-116 + 76*i/255) - calibration) / 20)
            x.extend(v * amplitude for v in impulse)
        pixels = self.check(x, 16, 16, 16, 1, rate=rate, peak=-25, floor=-116, ceiling=-40)
        self.assertEqual(pixels, [[palette(i) for i in range(256)]])

    def test_default_nonpooled_and_cropped_pooled_images(self):
        rng = random.Random(1690)
        x = [rng.uniform(-a, a) for a in (0, 2e-5, .00045, .01, .08, .6, .005, .0006, .02, 0)
             for _ in range(81)]
        basic = self.check(x, 64, 128, 19, ordinary=True)
        self.assertEqual((len(basic), len(basic[0])), (40, 40))
        pooled = self.check(x, 64, 128, 19, 23, first=3, last=53,
                            width=9, height=7, peak=-20, floor=-79.5, ceiling=-30.25,
                            ordinary=True)
        colors = {value for row in pooled for value in row}
        self.assertGreater(len(colors), 10)
        self.assertTrue({palette(0), palette(255)} <= colors)

    def test_empty_filters_around_impulse_and_short_selection(self):
        x = [0.] * 8 + [.75] + [0.] * 39
        sparse = self.check(x, 16, 16, 16, 256, rate=44100)
        self.assertEqual(sum(line[0] != palette(0) for line in sparse), 14)
        self.assertTrue(all(line[1:] == [palette(0)] * 2 for line in sparse))
        one = self.check(x[:9], 32, 64, 11, 7, peak=-45, width=1, height=1)
        self.assertEqual((len(one), len(one[0])), (1, 1))

    def test_two_bin_crop_keeps_adaptive_tick_precision(self):
        # Near 10 kHz these two bins differ by about 0.34 Hz. Five or
        # six significant digits cannot distinguish all nine labels.
        pixels = self.check([.5] * 16, 16, 65536, 16, 67, rate=22050, first=30000,
                            last=30001, width=1, height=2)
        self.assertEqual(pixels, [[palette(0)], [palette(0)]])


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
