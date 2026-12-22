"""CLI integration checks for event labels and independently scaled SVG marks."""

import base64
import csv
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
import wave
import xml.etree.ElementTree as ET


ROOT = Path(__file__).resolve().parents[1]
BINARY = ROOT / "sweepglass"
SVG = "{http://www.w3.org/2000/svg}"
DEMO = ("--fft", 512, "--hop", 80, "--start-s", "3.5", "--min-hz", 2000, "--max-hz", 7500,
        "--event-db", -32, "--event-min", 4, "--event-gap", 3)
# Expected coordinates from examples/high-calls.csv. Plot endpoints are
# exclusive frame indices. Waveform offsets are relative to sample 56,000.
PLOT = [(1, 1, 27, 164), (2, 2, 207, 344), (3, 3, 384, 526)]
WAVE = [(1, 1, 2376, 13336), (2, 2, 16776, 27736), (3, 3, 30936, 42296)]


class EventMarkTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="sweepglass event marks ")
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.source = self.root / "private_demo_9a.wav"
        examples = ROOT / "examples"
        if not (examples / "calls.wav").is_file():
            examples = BINARY.parent / "examples"
        self.source.write_bytes((examples / "calls.wav").read_bytes())
        self.labels = self.root / "label track.txt"
        self.chart = self.root / "marked waveform.svg"
        self.plot = self.root / "marked plot.svg"

    def snapshot(self):
        return {p.name: (p.stat().st_ino, p.read_bytes()) for p in self.root.iterdir()}

    def invoke(self, *args, code=0):
        before = self.snapshot() if code else None
        command = [BINARY, self.source, *args]
        result = subprocess.run(list(map(str, command)), cwd=self.root, capture_output=True,
                                text=True, timeout=20)
        self.assertEqual(result.returncode, code, f"{command!r}\n{result.stderr}")
        if code or "--quiet" in args:
            self.assertEqual(result.stdout, "")
        if code:
            self.assertEqual(self.snapshot(), before)
            self.assertIn("sweepglass:", result.stderr)
            self.assertNotIn(".sweepglass-", result.stderr)
        else:
            self.assertEqual(result.stderr, "")
        return result.stdout

    def check_marks(self, path, extent, count, expected):
        text = path.read_text(encoding="utf-8")
        self.assertNotIn("private_demo_9a", text)
        self.assertNotIn(self.root.name, text)
        doc = ET.fromstring(text)
        groups = list(doc.iterfind(".//{*}g[@id='events']"))
        self.assertEqual(len(groups), 1)
        self.assertEqual(int(groups[0].attrib["data-count"]), count)
        actual = []
        for rectangle in groups[0].iter(SVG + "rect"):
            attrs = [rectangle.attrib["data-" + key] for key in ("first-id", "last-id", "start", "end")]
            for value in attrs:
                self.assertRegex(value, r"^[0-9]+$")
            first, last, start, end = map(int, attrs)
            self.assertTrue(1 <= first <= last <= count)
            self.assertTrue(0 <= start < end <= extent)
            actual.append((first, last, start, end))
        self.assertEqual(sorted(actual), expected)
        return doc

    def check_plot_layers(self, doc, raw):
        image = doc.find(".//{*}image")
        self.assertIsNotNone(image)
        href = image.attrib["{http://www.w3.org/1999/xlink}href"]
        self.assertTrue(href.startswith("data:image/png;base64,"))
        self.assertEqual(base64.b64decode(href.split(",", 1)[1], validate=True), raw)
        tracks = [(p.attrib["data-track-id"], p.attrib["d"])
                  for p in doc.iterfind(".//{*}path[@data-track-id]")]
        self.assertTrue(tracks)
        return tracks

    def test_standalone_labels_and_individual_marked_charts_without_events_csv(self):
        help_text = subprocess.check_output([BINARY, "--help"], text=True, timeout=10)
        self.assertIn("--labels", help_text)
        self.assertIn("--mark-events", help_text)
        self.invoke(*DEMO, "--labels", self.labels, "--quiet")
        self.assertEqual(set(self.root.iterdir()), {self.source, self.labels})
        data = self.labels.read_bytes()
        self.assertTrue(data.endswith(b"\n"))
        lines = data.decode("utf-8").splitlines()
        self.assertEqual(len(lines), 3)
        self.assertEqual(lines[0], "3.648500000000\t4.333500000000\tEvent 1 (2250 Hz)")
        for index, line in enumerate(lines, 1):
            self.assertRegex(line, rf"^\d+\.\d{{12}}\t\d+\.\d{{12}}\tEvent {index} \([0-9.]+ Hz\)$")
        self.invoke(*DEMO, "--waveform", self.chart, "--mark-events", "--quiet")
        self.invoke(*DEMO, "--plot", self.plot, "--mark-events", "--quiet")
        self.check_marks(self.chart, 46400, 3, WAVE)
        self.check_marks(self.plot, 574, 3, PLOT)
        self.assertEqual(set(self.root.iterdir()), {self.source, self.labels, self.chart, self.plot})

    def test_marks_preserve_png_track_paths_labels_and_numerical_outputs(self):
        args = (*DEMO, "--overlay-tracks", 2, "--top", 4, "--floor-db", -50, "--refine",
                "--columns", 19, "--max-width", 61, "--max-height", 32, "--log-frequency",
                "--plot", self.plot, "--waveform", self.chart, "--quiet")
        tables = ("events", "features", "peaks", "tracks", "pitch", "channel-stats", "psd", "envelope", "spectrum")
        exports = {name: self.root / (name + ".csv") for name in tables}
        exports.update(labels=self.labels, png=self.root / "raw.png")
        flags = [item for name, path in exports.items() for item in ("--" + name, path)]
        self.invoke(*DEMO, "--labels", "standalone.txt", "--quiet")
        self.invoke(*args, *flags)
        expected = {name: path.read_bytes() for name, path in exports.items()}
        self.assertEqual(expected["labels"], (self.root / "standalone.txt").read_bytes())
        for path in (self.chart, self.plot):
            self.assertIsNone(ET.parse(path).find(".//{*}g[@id='events']"))
        original = self.check_plot_layers(ET.parse(self.plot).getroot(), expected["png"])
        for path in (self.plot, self.chart, *exports.values()):
            path.unlink()
        self.invoke(*args, *flags, "--mark-events")
        for name, path in exports.items():
            self.assertEqual(path.read_bytes(), expected[name], name)
        self.check_marks(self.chart, 46400, 3, WAVE)
        marked = self.check_marks(self.plot, 574, 3, PLOT)
        self.assertEqual(self.check_plot_layers(marked, expected["png"]), original)

    def write_bursts(self, frames, active, tail=0):
        tone = struct.pack("<hhhh", 0, 16384, 0, -16384) * 4
        quiet = bytes(len(tone))
        with wave.open(str(self.source), "wb") as stream:
            stream.setframerate(8192)
            stream.setsampwidth(2)
            stream.setnchannels(1)
            stream.writeframes(bytes(14) + b"".join(tone if i in active else quiet
                                                     for i in range(frames)) + bytes(2 * tail))

    def test_neighbor_grouping_uses_each_chart_extent_and_strict_pixel_cutoff(self):
        # Two quiet frames occupy exactly one of 1152 horizontal units. A
        # one-sample tail makes the same gap narrower on the waveform only.
        frames = 2304
        active = (0, 2, 5, 7, 9, 2303)
        plot_groups = [(1, 2, 0, 3), (3, 5, 5, 10), (6, 6, 2303, 2304)]
        for tail in (0, 1):
            with self.subTest(tail=tail):
                self.write_bursts(frames, active, tail)
                self.invoke("--start-sample", 7, "--fft", 16, "--hop", 16,
                            "--event-db", -20, "--event-min", 1, "--event-gap", 0,
                            "--mark-events", "--waveform", self.chart, "--plot", self.plot,
                            "--labels", self.labels, "--events", "events.csv", "--force", "--quiet")
                with (self.root / "events.csv").open(newline="", encoding="ascii") as stream:
                    rows = list(csv.DictReader(stream))
                self.assertEqual([int(r["first_frame"]) for r in rows], list(active))
                self.assertEqual(len(self.labels.read_bytes().splitlines()), len(active))
                self.check_marks(self.plot, frames, len(active), plot_groups)
                wave_groups = [(1, 5, 0, 10), plot_groups[-1]] if tail else plot_groups
                expected = [(a, b, start * 16, end * 16) for a, b, start, end in wave_groups]
                self.check_marks(self.chart, frames * 16 + tail, len(active), expected)

    def test_silence_has_an_empty_label_file_and_empty_mark_groups(self):
        self.write_bursts(9, ())
        options = ("--fft", 16, "--hop", 16, "--start-sample", 7,
                   "--event-db", -240, "--labels", self.labels, "--quiet")
        self.invoke(*options)
        self.assertEqual(self.labels.read_bytes(), b"")
        self.labels.write_bytes(b"previous labels")
        self.invoke(*options, "--waveform", self.chart, "--plot", self.plot,
                    "--mark-events", "--force")
        self.assertEqual(self.labels.read_bytes(), b"")
        self.check_marks(self.chart, 144, 0, [])
        self.check_marks(self.plot, 9, 0, [])

    def test_invalid_destinations_and_dependencies(self):
        for flags in (("--labels",), ("--labels", ""), ("--labels", "a", "--labels", "b"),
                      ("--labels", "a", "--inspect"), ("--mark-events", "--inspect"),
                      ("--mark-events",), ("--mark-events", "--plot", "p", "--mark-events"),
                      ("--plot", "p", "--event-db", -50), ("--waveform", "w", "--event-gap", 1),
                      ("--labels", "a", "--event-min", 0), ("--labels", "a", "--event-db", 1),
                      ("--plot", "p", "--mark-events", "--event-gap", 65536),
                      ("--waveform", "w", "--mark-events", "--overlay-tracks", 2)):
            with self.subTest(options=flags):
                self.invoke(*flags, code=2)
        for destination in ("--png", "--envelope", "--labels", "--events", "--features", "--psd"):
            with self.subTest(destination=destination):
                self.invoke(destination, "out", "--mark-events", code=2)

    def test_label_failures_leave_all_existing_outputs_alone(self):
        self.labels.write_bytes(b"prior labels")
        self.plot.write_bytes(b"prior plot")
        self.invoke("--labels", self.labels, "--waveform", self.chart, "--mark-events", code=1)
        self.invoke("--force", "--labels", self.source, "--plot", self.plot, "--mark-events", code=1)
        self.invoke("--quiet", "--force", "--labels", "absent/file.txt",
                    "--plot", self.plot, "--waveform", self.chart, "--mark-events", code=1)
        for flag in ("--events", "--plot", "--waveform", "--envelope", "--png", "--psd",
                     "--channel-stats", "--spectrum", "--pitch", "--features", "--peaks", "--tracks"):
            with self.subTest(flag=flag):
                self.invoke("--labels", self.labels, flag, "./" + self.labels.name, "--force", code=1)
        self.invoke(*DEMO, "--labels", self.labels, "--plot", self.plot,
                    "--force", "--mark-events", "--quiet")
        self.assertEqual(len(self.labels.read_bytes().splitlines()), 3)
        self.check_marks(self.plot, 574, 3, PLOT)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
