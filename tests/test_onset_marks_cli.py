"""Independent routing for onset labels, onset marks and event marks."""

import base64
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
import wave
import xml.etree.ElementTree as ET


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
HEIGHT = {"plot": 840, "waveform": 760}
GRID = ("--fft", 64, "--hop", 64, "--channel", 1)
PEERS = ("png", "plot", "peaks", "tracks", "features", "spectrum", "psd", "pitch",
         "events", "labels", "stereo", "coherence", "channel-stats", "audio", "band-audio",
         "waveform", "envelope", "delay", "aligned-audio", "bands", "band-plot", "flux", "onsets")


class OnsetMarksCliTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="private_marks_B37 ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "private_take_K62.wav"
        # Equal rises two frames apart, a quiet pulse, then a louder pulse.
        levels = (0, 16384, 0, 16384, 0, 256, 0, 24576, 0, 16384)
        with wave.open(str(self.source), "wb") as wav:
            wav.setnchannels(2)
            wav.setsampwidth(2)
            wav.setframerate(8192)
            wav.writeframes(b"".join(struct.pack("<hh", x, 0) for level in levels
                                     for x in (0, level, 0, -level) * 16))

    def snapshot(self):
        return {p.name: (p.stat().st_ino, p.stat().st_mtime_ns, p.read_bytes())
                for p in self.root.iterdir()}

    def invoke(self, *args, code=0):
        before = self.snapshot() if code or "--inspect" in args else None
        p = subprocess.run(list(map(str, [BINARY, self.source, *args])), cwd=self.root,
                           capture_output=True, text=True, timeout=12)
        self.assertEqual(p.returncode, code, f"{args!r}\n{p.stderr}")
        if before is not None:
            self.assertEqual(self.snapshot(), before)
        if code or "--quiet" in args:
            self.assertEqual(p.stdout, "")
        if code:
            self.assertIn("sweepglass:", p.stderr)
            self.assertNotIn(".sweepglass-", p.stderr)
        else:
            self.assertEqual(p.stderr, "")
        return p.stdout

    def export(self, names, *args):
        with tempfile.TemporaryDirectory(dir=self.root) as folder:
            paths = {name: Path(folder) / name for name in names}
            flags = [item for name, path in paths.items() for item in ("--" + name, path)]
            self.invoke(*args, *flags, "--quiet")
            self.assertEqual(set(Path(folder).iterdir()), set(paths.values()))
            return {name: path.read_bytes() for name, path in paths.items()}

    def check_svg(self, data, kind, onsets=None, events=None):
        self.assertNotIn(b"private_take_K62", data)
        self.assertNotIn(b"private_marks_B37", data)
        root = ET.fromstring(data)
        height = HEIGHT[kind] + 72 * ((onsets is not None) + (events is not None))
        self.assertEqual(root.get("height"), str(height))
        self.assertEqual(root.get("viewBox"), f"0 0 1440 {height}")
        ids = [node.get("id") for node in root.iter() if "id" in node.attrib]
        self.assertEqual(len(ids), len(set(ids)))
        for key, count in (("onsets", onsets), ("events", events)):
            groups = root.findall(f".//{{*}}g[@id='{key}']")
            self.assertEqual(len(groups), int(count is not None), key)
            if groups:
                self.assertEqual(groups[0].get("data-count"), str(count), key)
        return root

    def test_standalone_labels_and_individual_charts_without_csv(self):
        help_text = subprocess.check_output([BINARY, "--help"], text=True, timeout=10)
        for flag in ("--mark-onsets", "--onset-labels"):
            self.assertIn(flag, help_text)
        labels = self.root / "onset points.txt"
        for db, radius, count in ((-30, 0, 4), (-30, 4096, 1), (0, 0, 0)):
            with self.subTest(db=db, radius=radius):
                flags = (*GRID, "--onset-db", db, "--onset-radius", radius)
                text = self.invoke(*flags, "--onset-labels", labels, "--force")
                suffix = "" if count == 1 else "s"
                self.assertIn(f"{count} onset label{suffix} ", text)
                self.assertIn(labels.name, text)
                payload = labels.read_bytes()
                self.assertEqual(len(payload.decode("utf-8").splitlines()), count)
                self.assertNotIn(b"private_take_K62", payload)
                if not count:
                    self.assertEqual(payload, b"")
                for kind in HEIGHT:
                    chart = self.root / (kind + ".svg")
                    text = self.invoke(*flags, "--mark-onsets", "--" + kind, chart)
                    self.assertIn(f"{count} onset{suffix} marked", text)
                    self.check_svg(chart.read_bytes(), kind, onsets=count)
                    chart.unlink()
                self.assertEqual(set(self.root.iterdir()), {self.source, labels})

    def test_marks_are_independent_and_do_not_change_other_exports(self):
        common = ("--window", 64, "--fft", 128, "--hop", 21, "--start-sample", 13,
                  "--end-sample", 605, "--channel", "side", "--pair", "2,1",
                  "--min-hz", 1600, "--max-hz", 2480)
        controls = ("--overlay-tracks", 2, "--refine", "--phase", "--prominence-db", 3,
                    "--peak-spacing-hz", 130, "--log-frequency", "--max-height", 8,
                    "--event-db", -46, "--bands-per-octave", 6)
        flags = ("--onset-db", -45.5, "--onset-radius", 3)
        base = self.export(PEERS, *common, *controls, *flags)
        onsets = len(base["onsets"].splitlines()) - 1
        events = len(base["events"].splitlines()) - 1
        self.assertGreater(min(onsets, events), 0)
        labels = self.export(("onset-labels",), *common, *flags)["onset-labels"]
        self.assertEqual(len(labels.splitlines()), onsets)
        for marks in ((), ("--mark-events",), ("--mark-onsets",), ("--mark-events", "--mark-onsets")):
            with self.subTest(marks=marks):
                combined = self.export((*PEERS, "onset-labels"), *common, *controls, *flags, *marks)
                self.assertEqual(combined["onset-labels"], labels)
                for name, expected in base.items():
                    if name not in HEIGHT or not marks:
                        self.assertEqual(combined[name], expected, name)
                for kind in HEIGHT:
                    root = self.check_svg(combined[kind], kind,
                                          onsets if "--mark-onsets" in marks else None,
                                          events if "--mark-events" in marks else None)
                    if kind == "plot":
                        href = root.find(".//{*}image").get("{http://www.w3.org/1999/xlink}href")
                        self.assertEqual(base64.b64decode(href.split(",", 1)[1], validate=True), base["png"])

    def test_invalid_destinations_and_controls_remain_separate(self):
        for args in (("--onset-labels",), ("--onset-labels", ""), ("--inspect", "--onset-labels", "a"),
                     ("--onset-labels", "a", "--onset-labels", "b"), ("--mark-onsets", "--inspect"),
                     ("--mark-onsets", "--plot", "a", "--mark-onsets"),
                     ("--mark-onsets", "--plot", "a", "--event-db", -30),
                     ("--mark-events", "--waveform", "w", "--onset-db", -30),
                     ("--onset-labels", "a", "--event-min", 1), ("--labels", "a", "--onset-radius", 0),
                     ("--onset-labels", "a", "--onset-db", 1),
                     ("--mark-onsets", "--waveform", "w", "--onset-radius", 4097)):
            with self.subTest(options=args):
                self.invoke(*args, code=2)
        for name in ("png", "band-plot", "envelope", "flux", "onsets", "events", "onset-labels"):
            self.invoke("--mark-onsets", "--" + name, "new", code=2)

    def test_label_output_safety_and_force(self):
        labels = self.root / "prior labels.txt"
        labels.write_bytes(b"old labels")
        chart = self.root / "prior plot.svg"
        chart.write_bytes(b"old chart")
        self.invoke("--onset-labels", labels, "--plot", "new", "--mark-onsets", code=1)
        self.invoke("--onset-labels", self.source, "--plot", chart, "--force", code=1)
        self.invoke("--onset-labels", "missing/new", "--plot", chart, "--force", "--quiet", code=1)
        for name in PEERS:
            with self.subTest(other=name):
                self.invoke("--force", "--onset-labels", labels, "--" + name, "./" + labels.name, code=1)
        self.invoke(*GRID, "--onset-labels", labels, "--plot", chart, "--mark-onsets",
                    "--force", "--quiet")
        self.assertEqual(len(labels.read_bytes().splitlines()), 2)
        self.check_svg(chart.read_bytes(), "plot", onsets=2)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
