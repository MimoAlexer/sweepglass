"""Black-box waveform CLI, accessibility, export integrity and failure checks."""

import csv
import json
import math
import os
from pathlib import Path
import re
import struct
import subprocess
import sys
import tempfile
import unittest
import wave
import xml.etree.ElementTree as ET


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
SVG = "{http://www.w3.org/2000/svg}"
HEADER = ("column,start_sample,end_sample_exclusive,samples,minimum,minimum_sample,"
          "maximum,maximum_sample,dc_offset,rms")
OTHERS = ("png", "plot", "peaks", "tracks", "features", "spectrum", "stereo",
          "pitch", "events", "psd", "channel-stats")
RANGE = ("--start-sample", 11, "--end-sample", 346, "--channel", 2)
GRID = ("--fft", 64, "--hop", 23)


def right(i):
    # Both extrema lie after the last complete STFT frame in RANGE with GRID.
    if i == 342:
        return 32767
    if i == 343:
        return -32768
    return ((79 * i + 13) % 30001) - 15000


class WaveformCliTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="sweepglass waveform check ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / 'private_take_8za <L & R>.wav'
        self.chart = self.root / "private_graph_3x.svg"
        self.table = self.root / "private_numbers_7j.csv"
        with wave.open(str(self.source), "wb") as stream:
            stream.setnchannels(2)
            stream.setframerate(8192)
            stream.setsampwidth(2)
            stream.writeframes(b"".join(struct.pack("<hh", 0, right(i)) for i in range(16417)))

    def snapshot(self):
        return {p.name: (p.lstat().st_ino, p.lstat().st_mode,
                         os.readlink(p) if p.is_symlink() else p.read_bytes())
                for p in self.root.iterdir()}

    def invoke(self, *args, code=0):
        before = self.snapshot() if code else None
        cmd = [BINARY, self.source, *args]
        p = subprocess.run(list(map(str, cmd)), cwd=self.root, capture_output=True,
                           text=True, timeout=12)
        self.assertEqual(p.returncode, code, f"{cmd!r}\n{p.stderr}")
        if code or "--quiet" in args:
            self.assertEqual(p.stdout, "")
        if code:
            self.assertEqual(self.snapshot(), before)
            self.assertIn("sweepglass:", p.stderr)
            self.assertNotIn(".sweepglass-", p.stderr)
            return p.stderr
        self.assertEqual(p.stderr, "")
        return p.stdout

    def plan(self, *args):
        before = self.snapshot()
        plan = json.loads(self.invoke("--inspect", *args))
        self.assertEqual(self.snapshot(), before)
        return plan

    def rows(self):
        with self.table.open(encoding="ascii", newline="") as stream:
            reader = csv.DictReader(stream)
            self.assertEqual(reader.fieldnames, HEADER.split(","))
            rows = list(reader)
        self.assertTrue(rows)
        self.assertTrue(all(None not in r and None not in r.values() for r in rows))
        first = int(rows[0]["column"])
        self.assertEqual([int(r["column"]) for r in rows], list(range(first, first + len(rows))))
        return rows

    def check_svg(self):
        text = self.chart.read_text(encoding="utf-8")
        for private in (self.root.name, "private_take_8za", "private_graph_3x", "private_numbers_7j"):
            self.assertNotIn(private, text)
        self.assertNotRegex(text.lower(), r"<!doctype|<!entity|<\?xml-stylesheet|@import|file://")
        root = ET.fromstring(text)
        self.assertEqual(root.tag, SVG + "svg")
        self.assertEqual(root.get("role"), "img")
        for name in ("title", "desc"):
            node = root.find(SVG + name)
            self.assertIsNotNone(node, name)
            self.assertTrue("".join(node.itertext()).strip(), name)

        identifiers = [node.attrib["id"] for node in root.iter() if "id" in node.attrib]
        ids = set(identifiers)
        self.assertEqual(len(ids), len(identifiers), "duplicate SVG identifiers")
        self.assertTrue({"extrema", "rms", "dc"} <= ids)
        fragments = {"#" + name for name in ids}
        for node in root.iter():
            tag = node.tag.rsplit("}", 1)[-1].lower()
            self.assertNotIn(tag, {"script", "foreignobject", "audio", "video", "iframe"})
            for key, value in node.attrib.items():
                name = key.rsplit("}", 1)[-1].lower()
                self.assertFalse(name.startswith("on"), key)
                if name in ("src", "href", "base"):
                    self.assertIn(value, fragments)
                if name in ("aria-labelledby", "aria-describedby"):
                    self.assertTrue(value.split())
                    self.assertTrue(set(value.split()) <= ids, value)
        # Permit internal gradients, clipping paths and reusable vector shapes.
        for ref in re.findall(r"url\s*\(([^)]*)\)", text, flags=re.IGNORECASE):
            self.assertIn(ref.strip(" \r\n\t'\""), fragments)

    def test_help_and_read_only_column_plans(self):
        help_text = subprocess.check_output([BINARY, "--help"], text=True, timeout=10)
        for name in ("--waveform", "--envelope", "--columns"):
            self.assertIn(name, help_text)
        for args, width in (((), 1152), (("--columns", 1), 1), (("--columns", 16384), 16384),
                            (RANGE, 335), ((*RANGE, "--columns", 16384), 335),
                            ((*RANGE, "--columns", 13), 13), (("--end-sample", 1), 1)):
            with self.subTest(args=args):
                plan = self.plan(*args)
                self.assertEqual(plan["waveform"]["columns"], width)
                self.assertEqual(plan["csv"]["envelope_rows"], width)

    def test_standalone_svg_is_accessible_private_and_self_contained(self):
        for options in (("--channel", 1, "--end-sample", 1),
                        (*RANGE, "--columns", 1), (*RANGE, "--columns", 31)):
            with self.subTest(options=options):
                self.invoke("--waveform", self.chart, "--quiet", *options)
                self.check_svg()
                self.assertEqual(set(self.root.iterdir()), {self.source, self.chart})
                self.chart.unlink()

    def test_tiny_selection_has_one_column_per_real_sample(self):
        args = ("--start-sample", 340, "--end-sample", 346, "--channel", "side")
        self.invoke(*args, "--envelope", self.table, "--quiet")
        rows = self.rows()
        self.assertEqual(len(rows), 6)
        self.assertEqual(set(self.root.iterdir()), {self.source, self.table})
        for i, row in enumerate(rows, 340):
            value = -right(i) / 65536  # side = (left - right) / 2
            fields = ("start_sample", "end_sample_exclusive", "samples", "minimum_sample", "maximum_sample")
            self.assertEqual([int(row[k]) for k in fields], [i, i + 1, 1, i, i])
            for name in ("minimum", "maximum", "dc_offset"):
                self.assertAlmostEqual(float(row[name]), value, delta=1e-12)
            self.assertAlmostEqual(float(row["rms"]), abs(value), delta=1e-12)

    def test_combined_run_includes_tail_while_fft_keeps_its_original_grid(self):
        options = (*RANGE, *GRID)
        plan = self.plan(*options, "--columns", 13)
        self.assertEqual(plan["stft"]["ignored_tail_samples"], 18)
        self.assertEqual(plan["csv"]["envelope_rows"], 13)
        self.invoke(*options, "--features", "prior.csv", "--quiet")
        expected = (self.root / "prior.csv").read_bytes()
        self.invoke(*options, "--envelope", self.table, "--columns", 13, "--quiet")
        envelope = self.table.read_bytes()
        self.table.unlink()
        self.invoke(*options, "--columns", 13, "--envelope", self.table,
                    "--waveform", self.chart, "--features", "mixed.csv", "--quiet")
        self.assertEqual((self.root / "mixed.csv").read_bytes(), expected)
        self.assertEqual(self.table.read_bytes(), envelope)
        self.check_svg()
        rows = self.rows()
        self.assertEqual(len(rows), 13)
        cursor = 11
        for row in rows:
            start, end = int(row["start_sample"]), int(row["end_sample_exclusive"])
            self.assertEqual(start, cursor)
            self.assertTrue(start < end <= 346)
            self.assertEqual(int(row["samples"]), end - start)
            values = [right(i) / 32768 for i in range(start, end)]
            for key, fn in (("minimum", min), ("maximum", max)):
                index = int(row[key + "_sample"])
                self.assertTrue(start <= index < end)
                self.assertEqual(values[index - start], fn(values))
                self.assertAlmostEqual(float(row[key]), fn(values), delta=1e-12)
            self.assertAlmostEqual(float(row["dc_offset"]), math.fsum(values) / len(values), delta=1e-12)
            self.assertAlmostEqual(float(row["rms"]), math.sqrt(math.fsum(x*x for x in values)
                                                              / len(values)), delta=1e-12)
            cursor = end
        self.assertEqual(cursor, 346)
        self.assertEqual(int(min(rows, key=lambda r: float(r["minimum"]))["minimum_sample"]), 343)
        self.assertEqual(int(max(rows, key=lambda r: float(r["maximum"]))["maximum_sample"]), 342)

    def test_svg_draws_csv_bounds_extrema_means_and_rms(self):
        # Decode the stepped geometry independently in SVG viewBox units.
        for count in (1, 13, 335):
            self.invoke(*RANGE, "--columns", count, "--waveform", self.chart,
                        "--envelope", self.table, "--force", "--quiet")
            rows = self.rows()
            tree = ET.parse(self.chart)

            def sections(name):
                path = tree.find(f".//*[@id='{name}']").attrib["d"]
                return [(float(y), float(x)) for y, x in re.findall(r"V([\d.]+)H([\d.]+)", path)]

            def expected(field, reverse=False):
                position = "start_sample" if reverse else "end_sample_exclusive"
                baseline, scale = (646, 132) if field == "rms" else (302, 152)
                return [(baseline - scale * float(r[field]),
                         125 + 1152 * (int(r[position]) - 11) / 335)
                        for r in (rows[::-1] if reverse else rows)]

            for name, points in (("extrema", expected("maximum") + expected("minimum", True)),
                                 ("rms", expected("rms")), ("dc", expected("dc_offset"))):
                observed = sections(name)
                self.assertEqual(len(observed), len(points))
                for (actual_y, actual_x), (y, x) in zip(observed, points):
                    self.assertAlmostEqual(actual_x, x, delta=.000501)
                    self.assertAlmostEqual(actual_y, y, delta=.000501)

    def test_invalid_column_values_and_missing_destinations(self):
        for value in ("", 0, -1, 16385, "1.5", "1e2", 1 << 64):
            with self.subTest(value=value):
                self.invoke("--columns", value, "--inspect", code=2)
                self.invoke("--waveform", self.chart, "--columns", value, code=2)
        for args in (("--columns", 5), ("--columns", 5, "--plot", "plot.svg"),
                     ("--columns", 1152, "--channel-stats", "stats.csv"),
                     ("--columns", 12, "--columns", 12, "--envelope", self.table)):
            with self.subTest(args=args):
                self.invoke(*args, code=2)
        for flag in ("--waveform", "--envelope"):
            for suffix in ((), ("",), ("--quiet",), ("first", flag, "second"), ("any", "--inspect")):
                with self.subTest(flag=flag, args=suffix):
                    self.invoke(flag, *suffix, code=2)

    def test_standalone_failures_and_forced_destination_protection(self):
        self.chart.write_bytes(b"prior SVG")
        self.table.write_bytes(b"prior CSV")
        for flag, dest in (("--waveform", self.chart), ("--envelope", self.table)):
            with self.subTest(flag=flag):
                self.invoke(flag, dest, "--quiet", code=1)
                self.invoke(flag, self.source, "--force", code=1)
                self.invoke(flag, "missing/out", "--quiet", code=1)
                other = "--envelope" if flag == "--waveform" else "--waveform"
                self.invoke(flag, dest, other, "missing/out", "--force", code=1)
                for name in OTHERS:
                    with self.subTest(other=name):
                        self.invoke(flag, "same", "--" + name, "./same", "--force", code=1)
        self.invoke("--waveform", "same", "--envelope", "./same", "--force", code=1)
        self.invoke(*RANGE, "--waveform", self.chart, "--envelope", self.table,
                    "--columns", 5, "--force", "--quiet")
        self.check_svg()
        self.assertEqual(len(self.rows()), 5)
        self.source.write_bytes(self.source.read_bytes()[:-1])
        for flag, dest in (("--waveform", self.chart), ("--envelope", self.table)):
            self.invoke(flag, dest, "--quiet", "--force", code=1)

    def test_linked_destinations_do_not_replace_existing_files(self):
        try:
            os.link(self.source, self.table)
        except (OSError, NotImplementedError) as error:
            self.skipTest(f"hard links unavailable: {error}")
        self.invoke("--waveform", self.chart, "--envelope", self.table, "--force", code=1)
        self.table.unlink()
        try:
            self.chart.symlink_to("unrelated.svg")
        except (OSError, NotImplementedError) as error:
            self.skipTest(f"symbolic links unavailable: {error}")
        self.invoke("--waveform", self.chart, "--envelope", self.table, "--force", code=1)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
