"""Compare onset editor labels and both SVG time axes with independent CSV runs."""

import csv
import math
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
import wave
import xml.etree.ElementTree as ET


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
SVG = "{http://www.w3.org/2000/svg}"


def seconds(sample, rate):
    ticks = (2 * sample * 10**12 + rate) // (2 * rate)
    whole, part = divmod(ticks, 10**12)
    return f"{whole}.{part:012d}"


def bursts(levels):
    return [v for level in levels for v in [0, level, 0, -level] * 4]


def buckets(rows, axis, extent, start, m):
    result = {}
    for number, row in enumerate(rows, 1):
        position = (int(row["frame"]) if axis == "frames" else
                    int(row["start_sample"]) + m // 2 - start)
        # Double the coordinates so a half-frame offset stays exact.
        twice = 2 * position + int(axis == "frames")
        slot = (96 * twice) // extent
        result.setdefault(slot, []).append((number, position, float(row["rise"]), int(row["rise_bin"])))
    return list(result.values())


class OnsetMarkTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="sweepglass onset marks ")
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.source = self.root / "selected audio.wav"
        self.table = self.root / "onsets.csv"
        self.labels = self.root / "editor.txt"
        self.plot = self.root / "frames.svg"
        self.waveform = self.root / "samples.svg"

    def invoke(self, *options):
        cmd = [BINARY, self.source, "--quiet", "--force", *self.grid, *options]
        proc = subprocess.run(list(map(str, cmd)), cwd=self.root, capture_output=True, timeout=20)
        self.assertEqual(proc.returncode, 0, f"{proc.args!r}\n{proc.stderr!r}")

    def check_svg(self, path, rows, axis, extent, start, m, events):
        svg = ET.parse(path)
        self.assertEqual(svg.find(f".//{SVG}g[@id='events']") is not None, events)
        region, = svg.findall(f".//{SVG}g[@id='onsets']")
        self.assertEqual(region.get("data-axis"), axis)
        self.assertEqual(int(region.attrib["data-extent"]), extent)
        self.assertEqual(int(region.attrib["data-count"]), len(rows))
        expected = buckets(rows, axis, extent, start, m)
        marks = region.findall(f"{SVG}g[@class='onset']")
        self.assertEqual(len(marks), len(expected))
        for group, hits in zip(marks, expected):
            _, peak, rise, k = max(hits, key=lambda h: h[2])
            fields = ("first-id", "last-id", "first", "last", "peak", "bin")
            self.assertEqual(tuple(int(group.attrib["data-" + key]) for key in fields),
                             (hits[0][0], hits[-1][0], hits[0][1], hits[-1][1], peak, k))
            self.assertTrue(math.isclose(float(group.attrib["data-rise"]), rise, rel_tol=1e-10))
            line, = group.findall(f"{SVG}line")
            x = 125 + 576 * (2 * peak + int(axis == "frames")) / extent
            for name in ("x1", "x2"):
                self.assertAlmostEqual(float(line.attrib[name]), x, delta=0.001)
        return expected

    def check(self, values, *, start=5, rate=8192, m=16, n=16, hop=16, options=()):
        end = start + len(values)
        frames = 1 + max(0, (len(values) - m) // hop)
        samples = [32000] * start + values + [-32000] * m
        with wave.open(str(self.source), "wb") as file:
            file.setparams((1, 2, rate, len(samples), "NONE", "not compressed"))
            file.writeframes(struct.pack(f"<{len(samples)}h", *samples))
        self.grid = ("--start-sample", start, "--end-sample", end, "--window", m,
                     "--fft", n, "--hop", hop, *options)
        self.invoke("--onsets", self.table)
        original = self.table.read_bytes()
        with self.table.open(encoding="ascii", newline="") as stream:
            rows = list(csv.DictReader(stream))
        expected = []
        for i, row in enumerate(rows, 1):
            center = start + int(row["frame"]) * hop + m // 2
            self.assertEqual(center, int(row["start_sample"]) + m // 2)
            stamp = seconds(center, rate)
            expected.append(f"{stamp}\t{stamp}\tOnset {i} ({row['rise_hz']} Hz)\n")
        labels = "".join(expected).encode("ascii")
        self.invoke("--onset-labels", self.labels)
        self.assertEqual(self.labels.read_bytes(), labels)
        plot = ("--plot", self.plot, "--max-width", 37, "--max-height", 9)
        waveform = ("--waveform", self.waveform, "--columns", 29)
        self.invoke("--mark-onsets", *plot)
        by_frame = self.check_svg(self.plot, rows, "frames", frames, start, m, False)
        self.invoke(*waveform, "--mark-onsets")
        by_sample = self.check_svg(self.waveform, rows, "samples", len(values), start, m, False)
        self.invoke(*plot, *waveform, "--mark-onsets", "--mark-events", "--onsets", self.table,
                    "--onset-labels", self.labels)
        self.assertEqual(self.table.read_bytes(), original)
        self.assertEqual(self.labels.read_bytes(), labels)
        self.check_svg(self.plot, rows, "frames", frames, start, m, True)
        self.check_svg(self.waveform, rows, "samples", len(values), start, m, True)
        return rows, by_frame, by_sample

    def test_sparse_fractional_ties_and_unused_tail(self):
        x = bursts([0, 16000, 0, 0, 0, 8000, 0, 0, 0, 12000, 0, 0, 20000])
        rows, frames, samples = self.check(x + [32767] * 9)
        self.assertEqual([int(row["frame"]) for row in rows], [1, 5, 9, 12])
        self.assertEqual((len(frames), len(samples)), (4, 4))
        # 29/8192 is an exact half-picosecond tie with even lower digit.
        self.assertEqual(self.labels.read_bytes().splitlines()[0],
                         b"0.003540039063\t0.003540039063\tOnset 1 (2048 Hz)")

    def test_dense_equal_rises_pick_earliest_and_preserve_all_labels(self):
        levels = [0, 9000, 0, 26000, 0, 26000, 0, 5000]
        x = bursts(levels * 96 + (levels[1:] + levels[:1]) * 96)
        rows, frames, samples = self.check(x + [0] * 15, options=("--onset-radius", 0))
        self.assertEqual((len(rows), len(frames), len(samples)), (768, 192, 192))
        self.assertTrue(all(len(group) == 4 for group in frames))
        self.assertTrue(any(len(group) != 4 for group in samples))
        self.assertEqual(frames[0][1][2], frames[0][2][2])

    def test_exact_boundary_belongs_to_the_later_bucket(self):
        # 864 frames give 4.5 frames per bucket. Frame 4 lands exactly on
        # the first boundary and must join frame 6 rather than frame 2.
        x = bursts([19000 if j in (2, 4, 6, 860, 863) else 0 for j in range(864)])
        _, frames, _ = self.check(x, options=("--onset-radius", 0))
        self.assertEqual([[item[1] for item in g] for g in frames[:2]], [[2], [4, 6]])

    def test_overlap_frequency_crop_and_fractional_hertz(self):
        x = [0] * (32 + 22 * 9 + 8)
        for j in (24, 64, 135, 205):
            x[j] = 26000
        options = ("--onset-db", -60, "--onset-radius", 2, "--min-hz", 1722.65625,
                   "--max-hz", 1722.65625)
        rows, _, _ = self.check(x, start=17, rate=44100, m=32, n=128, hop=9, options=options)
        self.assertGreaterEqual(len(rows), 3)
        self.assertTrue(all(r["rise_hz"] == "1722.65625" for r in rows))

    def test_no_onsets_silent_short_and_thresholded(self):
        for x in ([0] * 200, [22000] * 9, bursts([0, 1200] * 5)):
            with self.subTest(length=len(x)):
                result = self.check(x, options=("--onset-db", -1))
                self.assertEqual(result, ([], [], []))
                self.assertEqual(self.labels.read_bytes(), b"")


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
