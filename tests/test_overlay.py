"""Check SVG trajectory selection and geometry using a separate tracks CSV."""

import base64
from collections import defaultdict
import csv
from itertools import groupby
import math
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
SIZE, RATE = 128, 8192
NUMBER = r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?"
COMMAND = re.compile(rf"([ML])\s*({NUMBER})[,\s]+({NUMBER})\s*")


def block(*tones, size=SIZE):
    return [round(32768 * sum(a * math.cos(math.tau * k * i / size) for k, a in tones))
            for i in range(size)]


def expected_paths(rows, count, frames, size, first, last, log):
    """Return visible hits and screen points in chronological order for each selected ID."""
    visible = defaultdict(list)
    if log:
        first = max(1, first)
    for row in rows:
        k = float(row["track_hz"]) * size / RATE
        if log and k == 0:
            continue
        j = int(row["frame"])
        if first == last:
            position = 0.5
        elif log:
            position = math.log(k / (first - .5)) / math.log((last + .5) / (first - .5))
        else:
            position = (k - first + .5) / (last - first + 1)
        x = 125 + 1152 * (j + .5) / frames
        y = 702 - 552 * position
        track = visible[int(row["track_id"])]
        segment = track[-1][3] + (j != track[-1][0] + 1) if track else 0
        track.append((j, x, y, segment, float(row["track_amplitude"])))

    def ranking(key):
        hits = visible[key]
        return -len(hits) * math.fsum(p[4] ** 2 for p in hits), -len(hits), key

    eligible = [key for key, hits in visible.items() if len(hits) >= 3]
    expected = {}
    for key in sorted(eligible, key=ranking)[:count]:
        points = []
        segment = None
        # Locate frame centers using integer arithmetic to avoid tie drift.
        for _, run in groupby(visible[key], key=lambda p: (2 * p[0] + 1) * 1152 // (2 * frames)):
            group = list(run)
            indices = range(len(group))
            keep = {0, len(group) - 1, min(indices, key=lambda i: group[i][2]),
                    max(indices, key=lambda i: group[i][2])}
            for i in sorted(keep):
                _, x, y, current, _ = group[i]
                points.append(("M" if current != segment else "L", x, y))
                segment = current
        expected[key] = len(visible[key]), points
    return expected


class OverlayTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="sweepglass overlay ")
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.source = self.root / "input.wav"

    def write(self, samples):
        # Duplicate channels permit the stereo export in the invariance test.
        with wave.open(str(self.source), "wb") as out:
            out.setnchannels(2)
            out.setsampwidth(2)
            out.setframerate(RATE)
            out.writeframes(b"".join(struct.pack("<hh", n, n) for n in samples))

    def invoke(self, *args, size=SIZE, hop=None, code=0):
        cmd = [BINARY, self.source, "--quiet", "--fft", size, "--hop", hop or size,
               "--floor-db", -40, *args]
        result = subprocess.run(list(map(str, cmd)), cwd=self.root, text=True,
                                capture_output=True, timeout=30)
        self.assertEqual(result.returncode, code, f"{result.args!r}\n{result.stderr}")
        self.assertEqual(result.stdout, "")
        self.assertEqual(bool(result.stderr), bool(code))

    def paths(self, document):
        found = {}
        for node in document.iterfind(".//{*}path[@data-track-id]"):
            key = int(node.attrib["data-track-id"])
            self.assertNotIn(key, found)
            data = node.attrib["d"].strip()
            points = []
            pos = 0
            while pos < len(data):
                match = COMMAND.match(data, pos)
                self.assertIsNotNone(match, data[pos:pos + 80])
                op, x, y = match.groups()
                points.append((op, float(x), float(y)))
                pos = match.end()
            found[key] = int(node.attrib["data-hits"]), points
        return found

    def compare(self, frames, *args, count=2, size=SIZE, hop=None, first=0, last=None,
                all_exports=False):
        with tempfile.TemporaryDirectory(dir=self.root) as folder:
            out = Path(folder)
            plot, no_csv = out / "both.svg", out / "only.svg"
            tracks = out / "tracks.csv"
            png = out / "raw.png"
            outputs = {"--tracks": tracks, "--png": png}
            if all_exports:
                for name in ("peaks", "features", "spectrum", "pitch", "stereo"):
                    outputs["--" + name] = out / (name + ".csv")
            extra = ["--refine"] if all_exports else []
            files = [arg for pair in outputs.items() for arg in pair]
            overlay = ["--overlay-tracks", count]
            self.invoke(*args, *files, *extra, size=size, hop=hop)
            baseline = {path: path.read_bytes() for path in outputs.values()}
            with tracks.open(newline="", encoding="utf-8") as stream:
                rows = list(csv.DictReader(stream))
            self.invoke(*args, "--plot", no_csv, *overlay, size=size, hop=hop)
            self.invoke(*args, *files, *extra, "--plot", plot, *overlay, "--force",
                        size=size, hop=hop)
            self.assertEqual(plot.read_bytes(), no_csv.read_bytes())
            for path, data in baseline.items():
                self.assertEqual(path.read_bytes(), data, path.name)
            doc = ET.parse(plot).getroot()
            image = doc.find(".//{*}image")
            href = image.get("{http://www.w3.org/1999/xlink}href", "")
            self.assertTrue(href.startswith("data:image/png;base64,"))
            self.assertEqual(base64.b64decode(href.split(",", 1)[1], validate=True), baseline[png])
            expected = expected_paths(rows, count, frames, size, first,
                                      size // 2 if last is None else last, "--log-frequency" in args)
            actual = self.paths(doc)
            self.assertEqual(set(actual), set(expected))
            for key, (hits, points) in expected.items():
                actual_hits, coords = actual[key]
                self.assertEqual(actual_hits, hits)
                self.assertEqual(len(coords), len(points))
                self.assertLessEqual(len(coords), 4 * 1152)
                for (op, x, y), (actual_op, px, py) in zip(points, coords):
                    self.assertEqual(actual_op, op)
                    self.assertAlmostEqual(px, x, delta=1e-6)
                    self.assertAlmostEqual(py, y, delta=1e-6)
            return rows, actual

    def test_crossing_tones_and_unchanged_exports(self):
        up = [k + .375 for k in range(13, 42, 4)]
        down = [k + .125 for k in range(41, 12, -4)]
        self.write([s for a, b in zip(up, down) for s in block((a, .5), (b, .25))])
        rows, paths = self.compare(8, "--top", 2, "--track-step", 5, "--track-gap", 2,
                                   all_exports=True)
        self.assertEqual(len(paths), 2)
        self.assertTrue(any(r["source"] == "estimated" for r in rows))
        self.assertEqual(sorted(hits for hits, _ in paths.values()), [8, 8])

    def test_cropped_overlapping_chirp_and_pooled_log_image(self):
        # The first center's instantaneous frequency is 7.35 bins. Each
        # subsequent center rises by an eighth bin, with 75% overlap.
        self.write([round(19000 * math.cos(math.tau / SIZE *
                                            (7.35 * j + .125 * (j - 64)**2 / 64)))
                    for j in range(2240)])
        options = ("--start-s", ".03125", "--end-s", ".25", "--min-hz", 502,
                   "--max-hz", 1000, "--top", 1, "--track-step", 2, "--log-frequency")
        # Samples [256, 2048), centers in bins 8..15.
        rows, full = self.compare(53, *options, first=8, last=15, hop=32)
        self.assertEqual(len(rows), 53)
        self.assertEqual(len(full), 1)
        _, small = self.compare(53, *options, "--max-width", 4, "--max-height", 2,
                                first=8, last=15, hop=32)
        self.assertEqual(small, full)

    def test_gap_starts_a_new_subpath(self):
        centers = [None, 10, 10, None, 10, 11, None, None, 12, 12, None, None]
        self.write([s for k in centers for s in (block() if k is None else block((k, .5)))])
        _, paths = self.compare(len(centers), "--top", 1, "--track-gap", 2)
        self.assertEqual(len(paths), 1)
        self.assertEqual("".join(p[0] for p in next(iter(paths.values()))[1]), "MLMLML")

    def test_dc_hidden_on_log_and_breaks_a_visible_track(self):
        self.write(block((0, .55), (12, .25)) * 8)
        rows, paths = self.compare(8, "--log-frequency", "--top", 2, count=1)
        self.assertEqual(len(paths), 1)
        self.assertEqual({r["bin"] for r in rows if int(r["track_id"]) in paths}, {"12"})
        centers = [3, 3, 2, 0, 0, 2, 3, 3]
        self.write([s for k in centers for s in block((k, .5))])
        _, paths = self.compare(8, "--log-frequency", "--top", 1, "--track-step", 4)
        self.assertEqual(sum(hits for hits, _ in paths.values()), 6)

    def test_score_rewards_duration_and_power(self):
        samples = []
        for j in range(12):
            tones = [(k, a) for k, a, duration in
                     [(7, .10, 12), (19, .22, 4), (35, .33, 3), (47, .29, 2)] if j < duration]
            samples.extend(block(*tones))
        self.write(samples)
        rows, paths = self.compare(12, "--top", 4, count=2)
        self.assertEqual({r["bin"] for r in rows if int(r["track_id"]) in paths}, {"7", "35"})

    def test_exact_score_ties_use_hit_count_then_id(self):
        # Six hits of amplitude .25 tie three of .5. The shorter track
        # starts louder, so it gets the lower ID but loses on hit count.
        self.write(block((0, .25), (64, .5)) * 3 + block((0, .25)) * 3)
        _, paths = self.compare(6, "--top", 2, count=1)
        self.assertEqual(list(paths), [2])
        self.write(block((0, .25), (64, .25)) * 6)
        _, paths = self.compare(6, "--top", 2, count=1)
        self.assertEqual(list(paths), [1])

    def test_single_bin_center_and_too_few_hits(self):
        self.write(block((13.3, .55)) * 5)
        for scale in [(), ("--log-frequency",)]:
            _, paths = self.compare(5, "--min-hz", 832, "--max-hz", 832, *scale,
                                    first=13, last=13, count=6)
            self.assertEqual(len(paths), 1)
            self.assertTrue(all(y == 426 for _, _, y in next(iter(paths.values()))[1]))
        for length in (1, 2):
            self.write(block((13, .5)) * length)
            self.assertEqual(self.compare(length)[1], {})
        self.write(block() * 8)
        self.assertEqual(self.compare(8)[1], {})

    def test_dense_path_keeps_extrema_in_order_across_gaps(self):
        # Exactly six frames per column. Each column has a distinct min
        # and max apart from the endpoints. Include a whole empty bucket
        # and a gap followed by a point that decimation will discard.
        size = 32
        tones = {k: block((k, .5), size=size) for k in range(4, 9)}
        tones[None] = [0] * size
        centers = [6, 8, 7, 4, 5, 6] * 1152
        centers[6 * 211:6 * 212] = [None] * 6
        centers[6 * 731:6 * 732] = [6, 8, None, 7, 4, 6]
        self.write([s for k in centers for s in tones[k]])
        _, paths = self.compare(len(centers), "--top", 1, "--track-gap", 6, "--track-step", 6,
                                "--max-width", 7, "--max-height", 9, size=size)
        self.assertEqual(len(paths), 1)
        hits, points = next(iter(paths.values()))
        self.assertEqual(hits, len(centers) - 7)
        self.assertEqual(len(points), 1151 * 4)
        self.assertEqual(sum(op == "M" for op, _, _ in points), 3)

    def test_nonintegral_frames_per_column(self):
        size = 32
        tones = {k: block((k, .45), size=size) for k in range(4, 9)}
        centers = ([6, 8, 7, 4, 5, 6] * 1001)[:5717]
        self.write([s for k in centers for s in tones[k]])
        _, paths = self.compare(len(centers), "--top", 1, "--track-step", 6, size=size)
        self.assertEqual(len(paths), 1)
        hits, points = next(iter(paths.values()))
        self.assertEqual(hits, len(centers))
        self.assertLess(len(points), hits)

    def test_requires_plot_and_valid_bounds(self):
        self.write(block((13, .5)) * 4)
        options = [("--png", "raw.png", "--overlay-tracks", 1),
                   ("--tracks", "tracks.csv", "--overlay-tracks", 2),
                   ("--plot", "plot.svg", "--overlay-tracks"),
                   ("--plot", "plot.svg", "--overlay-tracks", 1, "--overlay-tracks", 2)]
        for bad in ("0", "-1", "7", "1.5", "many"):
            options.append(("--plot", "plot.svg", "--overlay-tracks", bad))
        for option, value in [("--top", 33), ("--track-step", 0), ("--track-gap", 13)]:
            options.append(("--plot", "plot.svg", "--overlay-tracks", 1, option, value))
        for args in options:
            with self.subTest(args=args):
                self.invoke(*args, code=2)
                self.assertEqual(list(self.root.iterdir()), [self.source])


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
