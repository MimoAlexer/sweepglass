"""Source cue strips through standalone and simultaneous CLI exports."""

import base64
import math
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
FLAG = "--mark-cues"
CHARTS = {"plot": 840, "waveform": 760}
WAVS = ("audio", "band-audio", "aligned-audio")
GRID = ("--fft", 512, "--hop", 256, "--channel", 1, "--max-hz", 3008)
MODES = {
    "onsets": ("--onset-db", -30, "--onset-radius", 0),
    "events": ("--event-db", -20, "--event-gap", 0, "--event-min", 1),
    "notes": ("--note-gap", 1, "--note-min", 2, "--pitch-low", 120,
              "--pitch-high", 600, "--pitch-threshold", .8, "--a4-hz", 440),
}
PEERS = ("png", "plot", "peaks", "tracks", "features", "spectrum", "psd", "pitch",
         "events", "labels", "stereo", "coherence", "channel-stats", "waveform",
         "envelope", "delay", "bands", "band-plot", "flux", "onsets", "onset-labels",
         "harmonics", "notes", "note-labels", "midi", "cues")
ANALYSIS = (*GRID, *MODES["onsets"], *MODES["events"], *MODES["notes"],
            "--fundamental-hz", 220, "--log-frequency",
            "--overlay-tracks", 2, "--phase", "--refine", "--max-width", 10)


def cues(*points):
    entries = b"".join(struct.pack("<II4sIII", key, k, b"data", 0, 0, k) for key, k in points)
    return struct.pack("<4sII", b"cue ", 4 + len(entries), len(points)) + entries


def source_wav(metadata=cues((57261, 1024))):
    tones = (220, 220, 0, 220, 440, 440, 0, 440, 0, 220, 0)
    pcm = b"".join(struct.pack("<hh", round(16000 * math.sin(math.tau * hz * i / 8192)), 0)
                   for hz in tones for i in range(512))
    fmt = struct.pack("<4sIHHIIHH", b"fmt ", 16, 1, 2, 8192, 32768, 4, 16)
    body = b"WAVE" + fmt + struct.pack("<4sI", b"data", len(pcm)) + pcm + metadata
    return struct.pack("<4sI", b"RIFF", len(body)) + body


class MarkCuesCliTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="private_chart_H23 ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "private_take_K77.wav"
        self.source.write_bytes(source_wav())

    def snapshot(self):
        state = {}
        for path in self.root.iterdir():
            stat = path.stat()
            data = path.read_bytes() if stat.st_size <= 1048576 else None
            state[path.name] = stat.st_ino, stat.st_size, stat.st_mtime_ns, data
        return state

    def invoke(self, *args, source=None, code=0):
        before = self.snapshot() if code or "--inspect" in args else None
        cmd = [BINARY, source or self.source, *args]
        p = subprocess.run(list(map(str, cmd)), cwd=self.root, capture_output=True,
                           text=True, timeout=20)
        self.assertEqual(p.returncode, code, f"{cmd!r}\n{p.stderr}")
        if before is not None:
            self.assertEqual(self.snapshot(), before)
        if code or "--quiet" in args:
            self.assertEqual(p.stdout, "")
        if code:
            self.assertIn("sweepglass:", p.stderr)
            self.assertNotIn(".sweepglass-", p.stderr)
            return p.stderr
        self.assertEqual(p.stderr, "")
        return p.stdout

    def export(self, names, *args, source=None):
        with tempfile.TemporaryDirectory(dir=self.root) as folder:
            paths = {name: Path(folder) / name for name in names}
            flags = [item for name, path in paths.items() for item in ("--" + name, path)]
            self.invoke(*args, *flags, "--quiet", source=source)
            self.assertEqual(set(Path(folder).iterdir()), set(paths.values()))
            return {name: path.read_bytes() for name, path in paths.items()}

    def check_chart(self, doc, kind, count, events=None, onsets=None):
        self.assertNotIn(b"private_take_K77", doc)
        self.assertNotIn(b"private_chart_H23", doc)
        root = ET.fromstring(doc)
        counts = {"events": events, "onsets": onsets, "cues": count}
        expected = [key for key, value in counts.items() if value is not None]
        height = CHARTS[kind] + 72 * len(expected)
        self.assertEqual(root.get("height"), str(height))
        self.assertEqual(root.get("viewBox"), f"0 0 1440 {height}")
        groups = [node for node in root.iterfind(".//{*}g") if node.get("id") in counts]
        self.assertEqual([node.get("id") for node in groups], expected)
        for node in groups:
            self.assertEqual(node.get("data-count"), str(counts[node.get("id")]))
        return root

    def test_each_chart_draws_original_id_without_a_csv(self):
        help_text = subprocess.check_output([BINARY, "--help"], text=True, timeout=10)
        self.assertIn(FLAG, help_text)
        together = self.export(CHARTS, *GRID, FLAG)
        for kind in CHARTS:
            path = self.root / (kind + ".svg")
            summary = self.invoke(*GRID, "--" + kind, path, FLAG)
            self.assertIn(path.name, summary)
            data = path.read_bytes()
            self.assertEqual(data, together[kind])
            root = self.check_chart(data, kind, 1)
            strip = root.find(".//{*}g[@id='cues']")
            self.assertIn(b"57261", ET.tostring(strip))
        self.assertEqual(len(list(self.root.iterdir())), 3)

    def test_empty_cues_closed_crops_and_duplicate_positions(self):
        records = cues((0, 0), (37, 1000), (12, 1000), (88, 4200), (99, 5632))
        for metadata, bounds, count in (
            (b"", (), 0), (cues(), (), 0), (records, (), 5),
            (records, ("--start-cue", 37, "--end-cue", 88), 3),
            (records, ("--start-sample", 1001, "--end-sample", 4200), 1),
            (records, ("--start-sample", 1001, "--end-sample", 4199), 0),
        ):
            with self.subTest(size=len(metadata), bounds=bounds):
                self.source.write_bytes(source_wav(metadata))
                outputs = self.export((*CHARTS, "cues"), *GRID, *bounds, FLAG)
                self.assertEqual(len(outputs["cues"].splitlines()) - 1, count)
                for kind in CHARTS:
                    self.check_chart(outputs[kind], kind, count)

    def test_original_marker_is_independent_of_embedding_and_other_strips(self):
        formats = (*PEERS, *WAVS)
        self.assertEqual(len(set(formats)), 29)
        # These three counts intentionally differ from each other and from
        # the single source cue. All switches operate in the same invocation.
        common = (*ANALYSIS, "--embed-cues", "notes")
        baseline = self.export(formats, *common)
        count = {key: len(baseline[key].splitlines()) - 1 for key in ("events", "onsets", "notes")}
        self.assertEqual(len(set(count.values()) | {1}), 4)
        for marks in ((), ("--mark-events",), ("--mark-onsets",), ("--mark-events", "--mark-onsets")):
            with self.subTest(marks=marks):
                marked = self.export(formats, *common, *marks, FLAG)
                for name, data in baseline.items():
                    if name not in CHARTS:
                        self.assertEqual(marked[name], data, name)
                for kind in CHARTS:
                    root = self.check_chart(marked[kind], kind, 1,
                                            count["events"] if "--mark-events" in marks else None,
                                            count["onsets"] if "--mark-onsets" in marks else None)
                    self.assertIn(b"57261", ET.tostring(root.find(".//{*}g[@id='cues']")))
                    if kind == "plot":
                        href = root.find(".//{*}image").get("{http://www.w3.org/1999/xlink}href")
                        self.assertEqual(base64.b64decode(href.split(",", 1)[1], validate=True), marked["png"])
        # The exported WAV now has the generated notes as its source cues.
        exported = self.root / "embedded.wav"
        exported.write_bytes(marked["audio"])
        reopened = self.export((*CHARTS, "cues"), *GRID, FLAG, source=exported)
        self.assertEqual(len(reopened["cues"].splitlines()) - 1, count["notes"])
        for kind in CHARTS:
            self.check_chart(reopened[kind], kind, count["notes"])


    def test_requires_charts_and_preserves_existing_files(self):
        prior = self.root / "prior.svg"
        prior.write_bytes(b"keep this chart")
        for args in (
            (), ("--inspect",), ("--plot", prior, FLAG, "--force"),
            ("--waveform", "a", "--onset-radius", 1), ("--plot", "b", "--event-db", -40),
            ("--plot", "c", "--embed-cues", "events"), ("--waveform", "d", "--copy-cues"),
        ):
            with self.subTest(args=args):
                self.invoke(FLAG, *args, code=2)
        for name in ("png", "band-plot", "events", "onsets", "labels", "onset-labels",
                     "cues", "audio", "aligned-audio", "envelope"):
            with self.subTest(output=name):
                self.invoke("--" + name, prior, "--force", FLAG, code=2)
        self.invoke(FLAG, "--plot", prior, "--waveform", "new", code=1)
        self.invoke(FLAG, "--plot", self.source, "--force", code=1)
        self.invoke(FLAG, "--waveform", prior, "--cues", "./prior.svg", "--force", code=1)
        self.invoke(FLAG, "--plot", prior, "--quiet", "--force")
        self.check_chart(prior.read_bytes(), "plot", 1)

    def test_malformed_cues_only_fail_when_requested(self):
        plain = self.export(CHARTS, *GRID)
        for kind in CHARTS:
            self.check_chart(plain[kind], kind, None)
        prior = self.root / "prior.svg"
        prior.write_bytes(b"previous version")
        for reason, metadata in (
            ("past EOF", cues((1, 5633))),
            ("duplicate ID", cues((9, 1), (9, 2))),
            ("duplicate chunk", cues() + cues()),
            ("missing entry", struct.pack("<4sII", b"cue ", 4, 1)),
        ):
            with self.subTest(reason=reason):
                self.source.write_bytes(source_wav(metadata))
                self.assertEqual(self.export(CHARTS, *GRID), plain)
                for kind in CHARTS:
                    error = self.invoke(*GRID, FLAG, "--" + kind, prior, "--audio", "new.wav",
                                        "--force", "--quiet", code=1)
                    self.assertIn("cue", error.lower())


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
