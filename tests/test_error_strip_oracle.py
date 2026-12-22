"""Check comparison markers against exact half-sample SVG geometry."""

import csv
from fractions import Fraction
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET

if __package__:
    from .test_error_ranges_oracle import oracle, pcm16
else:
    from test_error_ranges_oracle import oracle, pcm16


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
SVG = "{http://www.w3.org/2000/svg}"
RATE = 44100
KEYS = ("first-id", "last-id", "start", "end", "before", "after")


def project(rows, start, n, window, hop, kind):
    # Work in half samples so neither odd hops nor gaps exactly one
    # plotting unit wide are rounded before deciding which runs merge.
    frames = 1 + max(0, n - window) // hop
    if kind == "plot" and frames > 1:
        axis, left, scale = "frames", 2 * start + window - hop, 2 * frames * hop
    else:
        axis, left, scale = "samples", 2 * start, 2 * n

    def clipped(i):
        return min(scale, max(0, 2 * i - left))

    groups = []
    for row in rows:
        key, a, b = row[:3]
        if groups and 1152 * (clipped(a) - clipped(groups[-1][3])) < scale:
            first, _, begin, _ = groups[-1]
            groups[-1] = first, key, begin, b
        else:
            groups.append((key, key, a, b))

    result = []
    for first, last, a, b in groups:
        data = (first, last, a, b, int(2 * a < left), int(2 * b > left + scale))
        center = 125 + Fraction(576 * (clipped(a) + clipped(b)), scale)
        width = max(Fraction(1), Fraction(1152 * (clipped(b) - clipped(a)), scale))
        x = min(1277 - width, max(125, center - width / 2))
        result.append((data, x, width))
    return axis, result


class ErrorStripTests(unittest.TestCase):
    def verify(self, path, expected, count):
        axis, groups = expected
        region, = ET.parse(path).findall(f".//{SVG}g[@id='errors']")
        self.assertEqual(region.attrib["data-axis"], axis)
        self.assertEqual(int(region.attrib["data-count"]), count)
        nodes = region.findall(f"{SVG}rect")
        self.assertEqual(len(nodes), len(groups), path.name)
        result = []
        for rect, (data, x, width) in zip(nodes, groups):
            actual = tuple(int(rect.attrib["data-" + key]) for key in KEYS)
            self.assertEqual(actual, data, path.name)
            for key, value in (("x", x), ("width", width)):
                self.assertLessEqual(abs(Fraction(rect.attrib[key]) - value),
                                     Fraction(1, 20000), (path.name, actual, key, value))
            result.append((actual, rect.attrib["x"], rect.attrib["width"]))
        return result

    def check(self, n, window, hop, spans, *, gap=0, start=37, origin=13):
        temp = tempfile.TemporaryDirectory(prefix="sweepglass error strips ")
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        ref, src = root / "reference.wav", root / "primary.wav"
        a = [((i * 83) % 101 - 50) / 512 for i in range(n)]
        # Samples exactly at the limit count as good, including inside bridges.
        b = [value + (.125 if i % 3 else 0.) for i, value in enumerate(a)]
        for begin, stop in spans:
            for i in range(begin, stop):
                b[i] = a[i] + (-.25 if i % 2 else .5)
        pcm16(ref, [-.75] * origin + a + [-.75] * 10, RATE)
        pcm16(src, [.75] * start + b + [.75] * 8, RATE)
        rows, labels, _ = oracle(a, b, .125, gap, start, origin, RATE)
        base = [BINARY, src, "--quiet", "--reference", ref, "--reference-start", origin,
                "--start-sample", start, "--end-sample", start + n, "--fft", 2 * window,
                "--window", window, "--hop", hop, "--error-gap", gap, "--mark-errors"]

        def run(*opts, status=0):
            args = list(map(str, [*base, *opts]))
            proc = subprocess.run(args, cwd=root, capture_output=True, timeout=20)
            self.assertEqual(proc.returncode, status, f"{args!r}\n{proc.stderr!r}")

        expected, results = {}, {}
        for kind in ("plot", "waveform"):
            path = root / f"{kind}.svg"
            extra = ["--columns", n] if kind == "waveform" else ["--max-width", n]
            run("--" + kind, path, *extra, "--error-limit", .125)
            expected[kind] = project(rows, start, n, window, hop, kind)
            results[kind] = self.verify(path, expected[kind], len(rows))

        run("--plot", "small-plot.svg", "--waveform", "small-waveform.svg",
            "--max-width", 3, "--max-height", 4, "--columns", 2,
            "--min-hz", 800, "--max-hz", 9500, "--log-frequency",
            "--error-ranges", "ranges.csv", "--error-labels", "labels.txt",
            "--check-error", .125, status=3 if rows else 0)
        for kind in results:
            small = self.verify(root / f"small-{kind}.svg", expected[kind], len(rows))
            self.assertEqual(small, results[kind])
        with (root / "ranges.csv").open(encoding="ascii", newline="") as f:
            records = list(csv.reader(f))[1:]
        self.assertEqual([r[:3] for r in records], [list(map(str, r[:3])) for r in rows])
        self.assertEqual((root / "labels.txt").read_bytes(), labels)
        return results

    def test_sample_gap_of_one_unit_does_not_merge(self):
        marks = self.check(2304, 32, 32, [(0, 1), (3, 4), (5, 6), (8, 9),
                                         (12, 13), (2303, 2304)], start=0)
        self.assertEqual(marks["plot"], marks["waveform"])
        self.assertEqual([m[0][:2] for m in marks["plot"]],
                         [(1, 1), (2, 3), (4, 4), (5, 5), (6, 6)])

    def test_exact_gap_on_odd_hop_frame_axis(self):
        # The plot spans 384 * 9 samples from an origin of 11.5, so three
        # good samples equal exactly one unit. The waveform spans more.
        spans = [(j, j + 1) for j in range(319, 399, 4)]
        marks = self.check(3483, 32, 9, spans)
        self.assertEqual(len(marks["plot"]), len(spans))
        self.assertEqual(len(marks["waveform"]), 1)

    def test_clipped_edges_and_exact_touches(self):
        touch = self.check(208, 64, 32, [(16, 17), (175, 176)])
        self.assertEqual([m[0][-2:] for m in touch["plot"]], [(0, 0), (0, 0)])
        beyond = self.check(208, 64, 32, [(0, 1), (8, 9), (177, 182), (207, 208)])
        self.assertEqual([m[0][-2:] for m in beyond["plot"]], [(1, 0), (0, 1)])
        self.assertEqual([Fraction(m[1]) for m in beyond["plot"]], [125, 1276])

    def test_partial_clipping_bridges_and_unframed_tail(self):
        spans = [(0, 1), (4, 5), (24, 27), (30, 31), (36, 41), (963, 969),
                 (970, 971), (4327, 4330), (4334, 4338), (4354, 4355)]
        marks = self.check(4355, 64, 13, spans, gap=1, origin=53)
        self.assertEqual(marks["plot"][0][0][-2:], (1, 0))
        self.assertEqual(marks["plot"][-1][0][-2:], (0, 1))

    def test_dense_geometry_merging_and_logical_gap_merging(self):
        spans = [(i, i + 1) for i in range(0, 4608, 2)]
        for gap, last in ((0, 2304), (1, 1)):
            with self.subTest(gap=gap):
                marks = self.check(4608, 128, 9, spans, gap=gap)
                for values in marks.values():
                    self.assertEqual([v[0][:2] for v in values], [(1, last)])

    def test_short_single_frame_and_empty_strips(self):
        for n in (1, 63, 64, 85):
            with self.subTest(n=n):
                marks = self.check(n, 64, 23, [(0, 1), (n - 1, n)])
                self.assertEqual(marks["waveform"], marks["plot"])
        self.assertEqual(self.check(237, 64, 23, []), {"waveform": [], "plot": []})


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
