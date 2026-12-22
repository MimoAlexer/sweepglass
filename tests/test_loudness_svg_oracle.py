"""Reconstruct loudness SVG curves from separate full-resolution histories."""

import csv
from decimal import Decimal
import io
import math
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET

if __package__:
    from .test_loudness_oracle import wav
else:
    from test_loudness_oracle import wav


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
START = 113
POINT = re.compile(r"([ML])\s*(\d+(?:\.\d{1,3})?)[,\s]+(\d+(?:\.\d{1,3})?)\s*")
SERIES = {"momentary": "momentary_lufs", "short-term": "short_term_lufs"}


def reference(rows, field, columns, length, floor, ceiling):
    count = len(rows)
    buckets = [[] for _ in range(min(count, columns))]
    run = 0
    for row in rows:
        if not row[field]:
            run += 1
            continue
        tick = int(row["tick"])
        group = (tick - 1) * len(buckets) // count
        buckets[group].append((run, int(row["end_sample_exclusive"]), Decimal(row[field])))

    path = []
    previous = None
    for bucket in buckets:
        if not bucket:
            continue
        levels = [p[2] for p in bucket]
        # list.index picks the first extremum. Compare unclipped levels,
        # since distinct quiet values may sit on the same baseline.
        keep = {0, len(bucket) - 1, levels.index(min(levels)), levels.index(max(levels))}
        for i in sorted(keep):
            segment, sample, value = bucket[i]
            x = 125 + Decimal(1152 * (sample - START)) / length
            y = 560 - 350 * (max(floor, value) - floor) / (ceiling - floor)
            path.append(("M" if segment != previous else "L", x, y))
            previous = segment
    return path


class LoudnessSvgTests(unittest.TestCase):
    def curves(self, path, rows, columns, length):
        root = ET.parse(path)
        group, = root.findall(".//{*}g[@id='levels']")
        floor = Decimal(group.attrib["data-floor-lufs"])
        ceiling = Decimal(group.attrib["data-ceiling-lufs"])
        self.assertLess(floor, ceiling)
        paths = {}
        for name, field in SERIES.items():
            expected = reference(rows, field, columns, length, floor, ceiling)
            nodes = root.findall(f".//{{*}}path[@id='{name}']")
            self.assertEqual(len(nodes), int(bool(expected)), (name, columns))
            actual = []
            if nodes:
                code = nodes[0].attrib["d"].strip()
                offset = 0
                while offset < len(code):
                    match = POINT.match(code, offset)
                    self.assertIsNotNone(match, code[offset:offset + 60])
                    command, x, y = match.groups()
                    actual.append((command, Decimal(x), Decimal(y)))
                    offset = match.end()
            self.assertEqual(len(actual), len(expected), (name, columns))
            for index, (found, wanted) in enumerate(zip(actual, expected)):
                tag = (name, columns, index, found, wanted)
                self.assertEqual(found[0], wanted[0], tag)
                for got, target in zip(found[1:], wanted[1:]):
                    self.assertLessEqual(abs(got - target), Decimal(".000500001"), tag)
            paths[name] = actual
        return paths

    def check(self, levels, sizes, *, rate=11025, tail=721, pair=False):
        temp = tempfile.TemporaryDirectory(prefix="sweepglass loudness curves ")
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        cycle = [math.sin(math.tau * i / 12) for i in range(12)]
        n = (len(levels) * rate + 9) // 10
        selected = [levels[i * 10 // rate] * cycle[i % 12] for i in range(n)] + [.875] * tail
        audio = [.75] * START + selected + [-.875] * 799
        channels = [audio, [-v for v in audio]] if pair else [audio]
        source = root / "input.wav"
        source.write_bytes(wav(channels, rate, True))
        args = [BINARY, source, "--quiet", "--allow-float", "--start-sample", START,
                "--end-sample", START + len(selected)]
        if pair:
            args += ["--loudness-mode", "pair"]

        def run(*options):
            cmd = list(map(str, [*args, *options]))
            proc = subprocess.run(cmd, cwd=root, capture_output=True, timeout=15)
            self.assertEqual(proc.returncode, 0, f"{cmd!r}\n{proc.stderr!r}")

        run("--loudness-history", "independent.csv")
        raw = (root / "independent.csv").read_bytes()
        rows = list(csv.DictReader(io.StringIO(raw.decode("ascii"))))
        self.assertEqual(len(rows), len(levels))
        plots = {}
        for width in sizes:
            svg = root / f"curve-{width}.svg"
            if width is None:
                run("--loudness-plot", svg)
            else:
                combined = root / f"history-{width}.csv"
                run("--loudness-plot", svg, "--columns", width, "--loudness-history", combined)
                self.assertEqual(combined.read_bytes(), raw)
            plots[width] = self.curves(svg, rows, width or 1152, len(selected))
        return plots

    def test_fractional_crop_and_compression_use_full_clock(self):
        levels = [.01 + ((i * 47) % 79) / 100 for i in range(67)]
        plots = self.check(levels, [None, 1, 5, 16384], tail=1013, pair=True)
        self.assertEqual(plots[None], plots[16384])
        for name, size in (("momentary", 64), ("short-term", 38)):
            self.assertEqual(len(plots[None][name]), size)
            self.assertLess(plots[None][name][-1][1], 1277)
            self.assertLessEqual(len(plots[1][name]), 4)
            self.assertLess(len(plots[5][name]), size)

    def test_missing_runs_survive_one_column(self):
        levels = [.6] * 8 + [0.] * 37 + [.02] * 8 + [0.] * 37 + [.25] * 11
        plots = self.check(levels, [None, 1, 3, 13])
        for name in SERIES:
            self.assertEqual(sum(op == "M" for op, _, _ in plots[None][name]), 3)
            self.assertGreaterEqual(sum(op == "M" for op, _, _ in plots[1][name]), 2)

    def test_steady_plateaus_and_very_low_values(self):
        levels = [.05] * 8 + [1e-10] * 17 + [.5] * 12 + [.03] * 10
        plots = self.check(levels, [None, 1, 4], rate=12000, tail=0)
        self.assertEqual(plots[None]["momentary"][-1][1], 1277)

    def test_no_ticks_silence_and_one_point(self):
        for levels in ([], [0.] * 35, [.1] * 4, [.1] * 30):
            with self.subTest(ticks=len(levels)):
                paths = self.check(levels, [None, 1])[None]
                if len(levels) in (0, 35):
                    self.assertEqual(paths, {"momentary": [], "short-term": []})
                else:
                    name = "momentary" if len(levels) == 4 else "short-term"
                    self.assertEqual([p[0] for p in paths[name]], ["M"])


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
