"""Check the spectrogram display range independently of the peak threshold."""

import base64
from bisect import bisect_right
import math
from pathlib import Path
import random
import struct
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
RATE = 8192
STOPS = [(7, 12, 29), (22, 31, 68), (42, 57, 111), (48, 87, 143), (34, 125, 157),
         (36, 164, 157), (108, 200, 150), (232, 222, 125), (255, 249, 211)]
TABLES = ("spectrum", "peaks", "tracks", "bands", "features", "psd", "flux", "onsets")


def palette(index):
    # The interpolation denominator is odd, so integer rounding is unambiguous.
    i, r = divmod(index * (len(STOPS) - 1), 255)
    if not r:
        return STOPS[i]
    return tuple(((255 - r) * a + r * b + 127) // 255 for a, b in zip(STOPS[i], STOPS[i + 1]))


def color(db, low, high):
    fraction = min(1.0, max(0.0, (db - low) / (high - low)))
    return palette(math.floor(255 * fraction + 0.5))


def spans(first, last, height, log):
    groups = [[] for _ in range(height)]
    if log:
        # Raising doubled geometric row edges to height removes the roots
        # and makes all bin and midpoint comparisons exact integers.
        a, b = 2 * first - 1, 2 * last + 1
        edges = [a**(height - i) * b**i for i in range(height + 1)]
        for k in range(first, last + 1):
            groups[bisect_right(edges, (2*k)**height) - 1].append(k)
        for i, group in enumerate(groups):
            if not group:
                midpoint = edges[i] * edges[i + 1]
                group.append(max(k for k in range(first, last + 1) if (2*k - 1)**(2*height) <= midpoint))
    else:
        for k in range(first, last + 1):
            groups[(k - first) * height // (last - first + 1)].append(k)
    return groups[::-1]


def reference(rows, low, high, log, max_width, max_height):
    levels = {(int(row["frame"]), int(row["bin"])): float(row["dbfs"]) for row in rows}
    frames = int(rows[-1]["frame"]) + 1
    first, last = max(int(log), int(rows[0]["bin"])), int(rows[-1]["bin"])
    width, height = min(frames, max_width), min(last - first + 1, max_height)
    times = [[] for _ in range(width)]
    for frame in range(frames):
        times[frame * width // frames].append(frame)
    return [[color(max(levels[t, k] for t in group for k in bins), low, high) for group in times]
            for bins in spans(first, last, height, log)]


def description(data):
    pos = 8
    while pos < len(data):
        length, tag = struct.unpack_from(">I4s", data, pos)
        if tag == b"tEXt":
            key, value = data[pos + 8:pos + 8 + length].split(b"\0", 1)
            if key == b"Description":
                return value.decode("latin-1")
        pos += 12 + length
    raise AssertionError("missing PNG Description")


def tones(levels, size=16):
    result = []
    for db in levels:
        amplitude = round((1 << 31) * 10**(db / 20)) if db is not None else 0
        result.extend([amplitude, 0, -amplitude, 0] * (size // 4))
    return result


class DisplayTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="sweepglass levels ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "recording.wav"

    def write(self, samples):
        self.source.write_bytes(wav(fmt(32, 1, RATE), pcm(samples, 32)))

    def bands(self, chart, rows, low, high):
        root, = ET.parse(chart).findall(".//{*}g[@id='bands']")
        self.assertEqual(float(root.attrib["data-floor-db"]), low)
        self.assertEqual(float(root.attrib["data-ceiling-db"]), high)
        groups = root.findall(".//{*}g[@class='band']")
        self.assertEqual(len(groups), len(rows))
        for group, row in zip(groups, rows):
            self.assertEqual(group.get("data-index"), row["band_index"] or "dc")
            def db(key):
                power = float(row[key])
                return 10 * math.log10(power) if power else -math.inf

            def y(level):
                return 168 + 468 * min(1.0, max(0.0, (high - level) / (high - low)))

            mean, maximum = db("mean_power"), db("max_power")
            rect, = group.findall("{*}rect[@class='mean']")
            self.assertAlmostEqual(float(rect.attrib["y"]), y(mean), delta=0.002)
            self.assertAlmostEqual(float(rect.attrib["height"]), 636 - y(mean), delta=0.002)
            caps = group.findall("{*}line[@class='maximum']")
            self.assertEqual(len(caps), int(maximum > low))
            for cap in caps:
                for key in ("y1", "y2"):
                    self.assertAlmostEqual(float(cap.attrib[key]), y(maximum), delta=0.002)

    def render(self, *args, peak=None, floor=None, ceiling=None, log=False, width=2048, height=1024):
        paths = {name: self.root / name for name in (*TABLES, "png", "plot", "band-plot")}
        cmd = [BINARY, self.source, "--force", "--quiet", "--max-width", width,
               "--max-height", height, *args]
        if log:
            cmd.append("--log-frequency")
        for key, value in (("--floor-db", peak), ("--display-floor-db", floor), ("--ceiling-db", ceiling)):
            if value is not None:
                cmd.extend([key, value])
        for key, path in paths.items():
            cmd.extend(["--" + key, path])
        result = subprocess.run(list(map(str, cmd)), cwd=self.root, capture_output=True, timeout=20)
        self.assertEqual(result.returncode, 0, f"{result.args!r}\n{result.stderr!r}")
        low = floor if floor is not None else (-90 if peak is None else peak)
        high = 0 if ceiling is None else ceiling
        data = {k: path.read_bytes() for k, path in paths.items()}
        self.assertIn(f"{low} to {high} dBFS", description(data["png"]))
        image, = ET.parse(paths["plot"]).findall(".//{*}image")
        href = image.attrib["{http://www.w3.org/1999/xlink}href"]
        self.assertTrue(href.startswith("data:image/png;base64,"))
        self.assertEqual(base64.b64decode(href.split(",", 1)[1], validate=True), data["png"])
        pixels = read_rgb(self, paths["png"])
        expected = reference(read_csv(paths["spectrum"])[1], low, high, log, width, height)
        self.assertEqual(pixels, expected)
        self.bands(paths["band-plot"], read_csv(paths["bands"])[1], low, high)
        return data, pixels

    def test_quiet_pcm32_visits_all_256_palette_entries(self):
        levels = [None] + [-128 + 72 * i / 255 for i in range(256)] + [-40]
        self.write(tones(levels))
        _, pixels = self.render("--fft", 16, "--hop", 16, "--min-hz", 2048, "--max-hz", 2048,
                                peak=-35, floor=-128, ceiling=-56)
        self.assertEqual(pixels[0], [STOPS[0]] + [palette(i) for i in range(256)] + [STOPS[-1]])
        self.assertFalse(read_csv(self.root / "peaks")[1])

    def test_pooled_linear_and_logarithmic_colors(self):
        rng = random.Random(427)
        x = [rng.randrange(-a, a + 1) for a in (0, 1000, 50000, 300000, 3000000, 0, 100, 7000)
             for _ in range(100)]
        self.write(x)
        for log in (False, True):
            for width, height, first, last in ((9, 13, 0, 64), (17, 42, 3, 47)):
                with self.subTest(log=log, height=height):
                    _, pixels = self.render("--window", 64, "--fft", 128, "--hop", 23,
                                            "--min-hz", first * 64, "--max-hz", last * 64,
                                            peak=-65, floor=-114.25, ceiling=-78.75,
                                            width=width, height=height, log=log)
                    colors = {rgb for row in pixels for rgb in row}
                    self.assertTrue({STOPS[0], STOPS[-1]} <= colors)
                    self.assertGreater(len(colors), 10)

    def test_display_changes_leave_all_numeric_exports_unchanged(self):
        self.write(tones([None, -105, -80, -65, -44, -23, -1], size=32))
        grid = ("--fft", 32, "--hop", 32)
        before, plain = self.render(*grid, peak=-50)
        after, expanded = self.render(*grid, peak=-50, floor=-120, ceiling=-70)
        self.assertNotEqual(plain, expanded)
        for name in TABLES:
            self.assertEqual(before[name], after[name], name)
        lowered, pixels = self.render(*grid, peak=-115, floor=-120, ceiling=-70)
        self.assertNotEqual(after["peaks"], lowered["peaks"])
        self.assertNotEqual(after["tracks"], lowered["tracks"])
        self.assertEqual(expanded, pixels)
        self.assertEqual(lowered["png"], after["png"])
        self.assertEqual(lowered["band-plot"], after["band-plot"])

    def test_implicit_floor_and_default_ceiling_match_explicit_values(self):
        self.write(tones([-120, -85, -70, -40, -15, -5] * 3))
        grid = ("--fft", 16, "--hop", 16)
        for peak, ceiling in ((None, None), (-63, None), (-72.5, -24)):
            with self.subTest(peak=peak, ceiling=ceiling):
                implicit, _ = self.render(*grid, peak=peak, ceiling=ceiling)
                explicit, _ = self.render(*grid, peak=peak, floor=peak if peak is not None else -90,
                                          ceiling=ceiling or 0)
                for name in implicit:
                    self.assertTrue(implicit[name] == explicit[name], name)

    def test_narrow_range_and_single_bin_log_axis(self):
        self.write(tones([-95, -60.301, -60.3, -60.2998, -60.2995, -60.2992, -60.299, -30]))
        for log in (False, True):
            _, pixels = self.render("--fft", 16, "--hop", 16, "--min-hz", 2048, "--max-hz", 2048,
                                    floor=-60.3, ceiling=-60.299, log=log)
            self.assertEqual(pixels[0][0], STOPS[0])
            self.assertEqual(pixels[0][-1], STOPS[-1])
            self.assertGreaterEqual(len(set(pixels[0])), 5)

    def test_band_mean_and_maximum_clip_independently(self):
        # One isolated tone gives a 12 dB gap between strongest and mean power.
        self.write(tones([-6] + [None] * 15, size=32))
        for low, high in ((-40, -16), (-16, -12), (-9, -8), (-90, -45)):
            with self.subTest(low=low, high=high):
                self.render("--fft", 32, "--hop", 32, "--min-hz", 2048, "--max-hz", 2048,
                            floor=low, ceiling=high)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
