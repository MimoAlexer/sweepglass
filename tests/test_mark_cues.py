"""Compare SVG cue group metadata and line positions to exact rational geometry."""

import csv
from fractions import Fraction
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
SVG = "{http://www.w3.org/2000/svg}"
MAX_ID = (1 << 32) - 1


def chunk(tag, raw):
    return tag + struct.pack("<I", len(raw)) + raw + bytes(len(raw) % 2)


def recording(n, markers):
    fmt = struct.pack("<HHIIHH", 1, 1, 44100, 44100, 1, 8)
    pcm = bytes((17 + 97 * i) % 256 for i in range(n))
    body = b"WAVE" + chunk(b"fmt ", fmt) + chunk(b"data", pcm)
    if markers:
        entries = b"".join(struct.pack("<II4sIII", key, MAX_ID - i, b"data", 0, 0, sample)
                           for i, (sample, key) in enumerate(reversed(markers)))
        body += chunk(b"cue ", struct.pack("<I", len(markers)) + entries)
    return chunk(b"RIFF", body)


def geometry(visible, start, length, window, hop, kind):
    frames = 1 + max(0, (length - window) // hop)
    if kind == "plot" and frames > 1:
        # The first pixel begins half a hop before the first analysis center.
        left = start + Fraction(window, 2) - Fraction(hop, 2)
        span = frames * hop
        axis = "frames"
    else:
        left, span, axis = start, length, "samples"
    groups = {}
    for sample, key in visible:
        raw = Fraction(sample - left, span)
        t = min(1, max(0, raw))
        bucket = min(191, int(192 * t))
        groups.setdefault(bucket, []).append((sample, key, raw, t))
    return axis, list(groups.values())


class MarkCueTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="sweepglass mark cues ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / "markers.wav"

    def invoke(self, *options):
        cmd = [BINARY, self.source, "--force", "--quiet", *self.settings, *options]
        result = subprocess.run(list(map(str, cmd)), cwd=self.root, timeout=20, capture_output=True)
        self.assertEqual(result.returncode, 0, f"{result.args!r}\n{result.stderr!r}")

    def check_svg(self, path, kind, expected):
        axis, groups = expected
        root = ET.parse(path)
        region, = root.findall(f".//{SVG}g[@id='cues']")
        self.assertEqual(region.get("data-axis"), axis)
        self.assertEqual(int(region.attrib["data-count"]), sum(map(len, groups)))
        nodes = region.findall(f"{SVG}g[@class='cue']")
        self.assertEqual(len(nodes), len(groups))
        result = []
        for node, points in zip(nodes, groups):
            keys = ("count", "first-id", "last-id", "first-sample", "last-sample",
                    "before", "after")
            found = tuple(int(node.attrib["data-" + k]) for k in keys)
            before = sum(raw < 0 for _, _, raw, _ in points)
            after = sum(raw > 1 for _, _, raw, _ in points)
            first, last = points[0], points[-1]
            self.assertEqual(found, (len(points), first[1], last[1], first[0], last[0],
                                     before, after), kind)
            line, = node.findall(f"{SVG}line")
            x1, x2 = (Fraction(line.attrib[k]) for k in ("x1", "x2"))
            self.assertEqual(x1, x2)
            self.assertLessEqual(abs(x1 - (125 + 1152 * first[3])), Fraction(1, 20000),
                                 (kind, found))
            result.append((found, x1))
        return result

    def check(self, length, window, hop, offsets, *, start=53, tail=19, by_id=False):
        end = start + length
        points = [(start + offset, (i * 2654435761 + 103) & MAX_ID)
                  for i, offset in enumerate(offsets)]
        if by_id:
            points += [(start, 0), (end, MAX_ID)]
            bounds = ("--start-cue", 0, "--end-cue", MAX_ID)
        else:
            bounds = ("--start-sample", start, "--end-sample", end)
        self.source.write_bytes(recording(end + tail, points))
        visible = sorted((sample, key) for sample, key in points if start <= sample <= end)
        self.settings = ("--window", window, "--fft", 2 * window, "--hop", hop, *bounds)
        table = self.root / "selected.csv"
        paths = {kind: self.root / (kind + ".svg") for kind in ("plot", "waveform")}
        expected = {kind: geometry(visible, start, length, window, hop, kind) for kind in paths}
        unpooled = {}
        for kind, path in paths.items():
            size = ("--columns", length) if kind == "waveform" else ()
            self.invoke("--mark-cues", "--" + kind, path, *size)
            unpooled[kind] = self.check_svg(path, kind, expected[kind])
        self.invoke("--plot", paths["plot"], "--waveform", paths["waveform"],
                    "--mark-cues", "--mark-events", "--mark-onsets", "--cues", table,
                    "--max-width", 5, "--max-height", 7, "--columns", 3)
        with table.open(newline="", encoding="ascii") as file:
            self.assertEqual([(int(r["sample"]), int(r["cue_id"])) for r in csv.DictReader(file)],
                             visible)
        for kind, path in paths.items():
            self.assertEqual(self.check_svg(path, kind, expected[kind]), unpooled[kind])
        return unpooled

    def test_clipped_edges_exact_limits_and_endpoint_duplicates(self):
        # 24 frames. The unbounded frame axis is [24,408] relative to the crop.
        offsets = [-1, 0, 1, 23, 24, 24, 25, 26, 40, 41, 140, 141, 405, 406,
                   407, 408, 408, 409, 412, 438, 439, 440]
        marks = self.check(439, 64, 16, offsets, by_id=True)
        self.assertEqual(marks["plot"][0][0][-2:], (4, 0))
        self.assertEqual(marks["plot"][-1][0][-2:], (0, 5))
        self.assertEqual(marks["plot"][0][1], 125)
        self.assertEqual(marks["plot"][-1][1], 1271)
        self.assertTrue(all(metadata[-2:] == (0, 0) for metadata, _ in marks["waveform"]))

    def test_dense_odd_hop_half_sample_edges_and_every_bucket(self):
        offsets = list(range(-1, 1538)) + [0, 1, 13, 13, 77, 78, 1301, 1536]
        marks = self.check(1536, 32, 7, offsets)
        self.assertEqual([len(marks[k]) for k in ("plot", "waveform")], [192, 192])

    def test_exact_six_unit_boundaries_and_last_bucket(self):
        offsets = [0, 1, 15, 16, 17, 31, 32, 64, 65, 80, 111, 112, 113,
                   799, 800, 801, 1024, 2224, 2432, 3039, 3040, 3055, 3056, 3072]
        marks = self.check(3072, 16, 16, offsets, start=0, tail=0)
        self.assertEqual(marks["plot"], marks["waveform"])
        self.assertEqual(marks["plot"][-1][0][0], 2)

    def test_one_frame_uses_complete_selected_sample_span(self):
        for length in (1, 127, 512, 590):
            with self.subTest(length=length):
                offsets = [0, 1, length // 2, max(0, length - 5), length]
                marks = self.check(length, 512, 81, offsets, start=17, tail=0)
                self.assertEqual(marks["plot"], marks["waveform"])
                self.assertEqual(marks["plot"][-1][1], 1277)

    def test_zero_visible_markers(self):
        for offsets in ([], [-1, 330]):
            with self.subTest(offsets=offsets):
                marks = self.check(329, 64, 13, offsets)
                self.assertEqual(marks, {"plot": [], "waveform": []})


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
