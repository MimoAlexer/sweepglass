"""Rebuild chromagrams from separate pitch-class exports and check SVG labels."""

import base64
import math
from pathlib import Path
import random
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET

if __package__:
    from .test_cli import read_csv, read_rgb
    from .test_display_levels import color, palette
    from .test_loudness_oracle import wav
else:
    from test_cli import read_csv, read_rgb
    from test_display_levels import color, palette
    from test_loudness_oracle import wav


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
NAMES = "C C# D D# E F F# G G# A A# B".split()


def raster(rows, width, floor, ceiling):
    frames = len(rows)
    width = min(width or frames, frames)
    powers = [[0.] * width for _ in NAMES]
    for j, row in enumerate(rows):
        x = j * width // frames
        for k, label in enumerate(NAMES):
            v = float(row[label.replace("#", "_sharp")])
            powers[11-k][x] = max(powers[11-k][x], v)
    return [[color(10 * math.log10(p) if p else -math.inf, floor, ceiling)
             for p in line] for line in powers]


class ChromaPixelTests(unittest.TestCase):
    def chart(self, path, png):
        root = ET.parse(path).getroot()
        self.assertEqual(root.findtext("{*}title"), "Chromagram")
        image, = root.findall(".//{*}image")
        self.assertEqual(tuple(float(image.get(k)) for k in ("x", "y", "width", "height")),
                         (125, 150, 1152, 552))
        mime, encoded = image.attrib["{http://www.w3.org/1999/xlink}href"].split(",", 1)
        self.assertEqual(mime, "data:image/png;base64")
        self.assertEqual(base64.b64decode(encoded, validate=True), png)
        groups = root.findall(".//{*}g[@data-class]")
        self.assertCountEqual([int(g.get("data-class")) for g in groups], range(12))
        for group in groups:
            k = int(group.get("data-class"))
            label, = group.findall(".//{*}text")
            self.assertEqual(label.text, NAMES[k])
            self.assertAlmostEqual(float(label.get("y")) - 5, 702 - (k+.5)*46, delta=.001)

    def check(self, signal, m, n, hop, *, first=0, last=None, rate=11003,
              a4=None, width=None, peak=None, low=None, high=None, peers=False):
        tmp = tempfile.TemporaryDirectory(prefix="sweepglass chromagram ")
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        source = root / "source.wav"
        x = [.875] * 63 + signal + [-.75] * 73
        source.write_bytes(wav([x, [-v for v in x]], rate, True))
        args = [BINARY, source, "--quiet", "--allow-float", "--channel", "side",
                "--window", m, "--fft", n, "--hop", hop, "--start-sample", 63,
                "--end-sample", 63 + len(signal)]
        if a4 is not None:
            args += ["--a4-hz", a4]
        if first:
            args += ["--min-hz", (first-.25) * rate / n]
        if last is not None:
            args += ["--max-hz", (last+.25) * rate / n]

        def run(*controls):
            cmd = list(map(str, [*args, *controls]))
            proc = subprocess.run(cmd, cwd=root, capture_output=True, timeout=20)
            self.assertEqual(proc.returncode, 0, f"{cmd!r}\n{proc.stderr!r}")

        run("--chroma", "reference.csv")
        rows = read_csv(root / "reference.csv")[1]
        self.assertEqual(len(rows), 1 + max(0, len(signal) - m)//hop)
        for flag, value in (("--max-width", width), ("--floor-db", peak),
                            ("--display-floor-db", low), ("--ceiling-db", high)):
            if value is not None:
                args += [flag, value]
        run("--chroma-png", "only.png")
        run("--chroma-plot", "only.svg")
        extra = ["--png", "fft.png", "--log-frequency", "--reassign-image",
                 "--mel-png", "mel.png", "--max-height", 12] if peers else []
        run("--chroma-png", "joint.png", "--chroma-plot", "joint.svg",
            "--chroma", "joint.csv", *extra)
        self.assertEqual((root / "reference.csv").read_bytes(), (root / "joint.csv").read_bytes())
        if peers:
            for name in ("mel.png", "fft.png"):
                self.assertEqual(len(read_rgb(self, root / name)), 12)
        png = (root / "only.png").read_bytes()
        self.assertEqual(png, (root / "joint.png").read_bytes())
        for name in ("only.svg", "joint.svg"):
            self.chart(root / name, png)
        floor = low if low is not None else (peak if peak is not None else -90)
        pixels = read_rgb(self, root / "only.png")
        self.assertEqual(len(pixels), 12)
        self.assertEqual(pixels, raster(rows, width, floor, high if high is not None else 0))
        return pixels

    def test_ascending_semitones_map_bottom_c_to_top_b(self):
        # With 7040 Hz and a 512-point grid, bin 128 is exactly A6.
        keys = [round(128 * 2**((k-9)/12)) for k in range(12)]
        x = [.5 * math.cos(math.tau * key * i / 512) for key in keys for i in range(512)]
        pixels = self.check(x, 512, 512, 512, rate=7040, peers=True)
        self.assertEqual([max(range(12), key=lambda row: sum(pixels[row][j]))
                          for j in range(12)], list(reversed(range(12))))

    def test_every_palette_entry_on_isolated_a(self):
        # A midpoint impulse has Hann coefficient 1. For a 16-point FFT
        # its single selected interior bin contributes amplitude^2 / 48.
        levels = [-105 + 83*i/255 for i in range(256)]
        x = [v for level in levels
             for v in [0.] * 8 + [math.sqrt(48) * 10**(level/20)] + [0.] * 7]
        pixels = self.check(x, 16, 16, 16, rate=7040, first=1, last=1,
                            low=-105, high=-22, peak=-15)
        self.assertEqual(pixels[2], [palette(i) for i in range(256)])
        self.assertTrue(all(c == palette(0) for j, line in enumerate(pixels) if j != 2 for c in line))

    def test_pooled_frequency_crop_custom_scale_and_extreme_tunings(self):
        rng = random.Random(173)
        x = [rng.uniform(-v, v) for v in (0., 1e-6, 3e-4, .01, .04, .7, .002, .08, 0.)
             for _ in range(113)]
        for tuning in (432., 1e-306, 1e308):
            with self.subTest(a4=tuning):
                values = self.check(x, 64, 128, 23, first=4, last=51, width=11, peers=True,
                                    a4=tuning, peak=-55, low=-89.5, high=-26.25)
                colors = {c for line in values for c in line}
                self.assertTrue({palette(0), palette(255)} <= colors)
                self.assertGreater(len(colors), 15)

    def test_zero_energies_and_single_short_frame(self):
        for x, last in (([0.] * 91, None), ([.5] * 122, 0)):
            with self.subTest(last=last):
                pixels = self.check(x, 32, 64, 17, width=1, last=last)
                self.assertEqual(pixels, [[palette(0)]] * 12)
        pixels = self.check([0.] * 8 + [.75], 32, 64, 11, peak=-55)
        self.assertEqual(len(pixels[0]), 1)
        self.assertTrue(any(line[0] != palette(0) for line in pixels))


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
