"""Error highlights on both SVG timelines and their interaction with exports."""

import base64
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
FLAG = "--mark-errors"
HEIGHTS = {"plot": 840, "waveform": 760}
STRIPS = ("events", "onsets", "errors", "cues")
RATE, START, OTHER, COUNT = 8000, 21, 33, 557
EDITS = {0: .125, 1: -.25, 2: .5, 5: .375, 9: -.5, 510: .25, 513: -.5, 556: .375}
PEERS = ("png", "plot", "peaks", "tracks", "features", "spectrum", "psd", "pitch",
         "events", "labels", "stereo", "coherence", "channel-stats", "waveform",
         "envelope", "delay", "bands", "band-plot", "flux", "onsets", "onset-labels",
         "harmonics", "notes", "note-labels", "midi", "cues", "audio", "aligned-audio",
         "noise-profile", "band-audio", "residual-audio", "float-audio", "matrix", "complex-matrix", "npz",
         "compare", "compare-frames", "pair-audio", "difference-audio", "compare-summary",
         "error-ranges", "error-labels")


def recording(reference=False, broken=False):
    # Edits at 513 and 556 are outside every complete STFT window. A
    # malformed final reference sample must still stop a marks-only run.
    start = OTHER if reference else START
    data = bytearray()
    for n in range(-start, COUNT):
        value = (0, .125, .25, .125, 0, -.125, -.25, -.125)[n % 8] if n // 128 in (0, 2) else 0
        if reference:
            value += EDITS.get(n, 0)
            data.extend(struct.pack("<d", float("nan") if broken and n == COUNT - 1 else value))
        else:
            data.extend(struct.pack("<hh", 4096, int(value * 32768)))
    tag, channels, stride, bits = (3, 1, 8, 64) if reference else (1, 2, 4, 16)
    fmt = struct.pack("<4sIHHIIHH", b"fmt ", 16, tag, channels, RATE, RATE * stride, stride, bits)
    body = b"WAVE" + fmt + struct.pack("<4sI", b"data", len(data)) + data
    if not reference:
        points = (START, START + 136, START + COUNT)
        cues = b"".join(struct.pack("<II4sIII", i, k, b"data", 0, 0, k) for i, k in enumerate(points))
        body += struct.pack("<4sII", b"cue ", 4 + len(cues), len(points)) + cues
    return b"RIFF" + struct.pack("<I", len(body)) + body


class ErrorStripCliTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="private_studio_19 ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / "input_Q45.wav"
        self.ref = self.root / "reference_K63.wav"
        self.source.write_bytes(recording())
        self.ref.write_bytes(recording(True))
        self.primary = ("--channel", 2, "--start-sample", START, "--window", 128, "--fft", 256, "--hop", 64)
        self.args = (*self.primary, "--allow-float", "--reference", self.ref, "--reference-start", OTHER)

    def snapshot(self):
        return {p.name: (p.stat().st_ino, p.stat().st_mtime_ns, p.read_bytes())
                for p in self.root.iterdir()}

    def invoke(self, *args, code=0):
        before = self.snapshot() if code in (1, 2) else None
        cmd = [str(item) for item in (BINARY, self.source, *args)]
        result = subprocess.run(cmd, cwd=self.root, capture_output=True, timeout=20)
        self.assertEqual(result.returncode, code, f"{cmd!r}\n{result.stderr}")
        if before is not None:
            self.assertEqual(self.snapshot(), before)
            self.assertEqual(result.stdout, b"")
            self.assertIn(b"sweepglass:", result.stderr)
            return result.stderr.decode()
        self.assertEqual(result.stderr, b"")
        if "--quiet" in args:
            self.assertEqual(result.stdout, b"")
        return result.stdout

    def export(self, names, *args, code=0):
        with tempfile.TemporaryDirectory(dir=self.root) as folder:
            paths = {name: Path(folder) / name for name in names}
            flags = [token for key, path in paths.items() for token in ("--" + key, path)]
            stdout = self.invoke(*args, *flags, code=code)
            self.assertEqual(set(Path(folder).iterdir()), set(paths.values()))
            return stdout, {name: path.read_bytes() for name, path in paths.items()}

    def chart(self, kind, data, **counts):
        for token in (b"private_studio_19", b"input_Q45", b"reference_K63"):
            self.assertNotIn(token, data)
        root = ET.fromstring(data)
        height = HEIGHTS[kind] + 72 * len(counts)
        self.assertEqual(root.get("height"), str(height))
        self.assertEqual(root.get("viewBox"), f"0 0 1440 {height}")
        groups = [node for node in root.iterfind(".//{*}g") if node.get("id") in STRIPS]
        self.assertEqual([node.get("id") for node in groups], [key for key in STRIPS if key in counts])
        for node in groups:
            self.assertEqual(node.get("data-count"), str(counts[node.get("id")]))
        return root

    def test_marks_alone_no_csv_and_exit_status(self):
        base = (*self.args, FLAG, "--quiet", "--error-gap", 2)
        _, combined = self.export(HEIGHTS, *base, "--error-limit", .125)
        for kind in HEIGHTS:
            with self.subTest(kind=kind):
                _, single = self.export((kind,), *base, "--check-error", .125, code=3)
                self.assertEqual(single[kind], combined[kind])
                self.chart(kind, single[kind], errors=4)
        for controls, count in ((("--check-error", .5), 0), (("--error-limit", .125), 6),
                                (("--error-gap", 0xffffffff), 1)):
            _, output = self.export(HEIGHTS, *self.args, FLAG, *controls, "--quiet")
            for kind in HEIGHTS:
                self.chart(kind, output[kind], errors=count)

        # One real sample under a padded window, with the default limit and gap.
        _, tiny = self.export(HEIGHTS, *self.args, "--end-sample", START + 1, FLAG, "--quiet")
        for kind in HEIGHTS:
            self.chart(kind, tiny[kind], errors=1)

    def test_strip_order_and_counts_preserve_raster_and_all_peers(self):
        args = (*self.args, "--summary", "--check-error", .125, "--error-gap", 2,
                "--mark-cues", "--mark-onsets", "--mark-events", "--onset-db", -50,
                "--fundamental-hz", 250, "--noise-range", "0:256", "--overlay-tracks", 2,
                "--max-width", 3, "--max-height", 12, "--reassign-image", "--columns", 24)
        before, plain = self.export(PEERS, *args, code=3)
        after, marked = self.export(PEERS, *args, FLAG, code=3)
        self.assertEqual(before, after)
        self.assertEqual(json.loads(after)["channel"], "2")
        self.assertEqual(json.loads(marked["compare-summary"])["exceeded_samples"], 7)
        for name, data in plain.items():
            if name not in HEIGHTS:
                self.assertEqual(marked[name], data, name)
        counts = {key: len(plain[key].splitlines()) - 1 for key in ("events", "onsets", "cues")}
        self.assertEqual(counts, {"events": 2, "onsets": 1, "cues": 3})
        self.assertEqual(len(plain["error-ranges"].splitlines()) - 1, 4)
        for kind in HEIGHTS:
            self.chart(kind, plain[kind], **counts)
            root = self.chart(kind, marked[kind], errors=4, **counts)
            if kind == "plot":
                uri = root.find(".//{*}image").get("{http://www.w3.org/1999/xlink}href")
                self.assertEqual(base64.b64decode(uri.split(",", 1)[1], validate=True), plain["png"])

    def test_unmarked_charts_are_independent_of_reference_analysis(self):
        _, original = self.export(HEIGHTS, *self.primary, "--quiet")
        _, with_report = self.export((*HEIGHTS, "error-ranges", "compare-summary"), *self.args,
                                     "--error-limit", .125, "--error-gap", 2, "--quiet")
        for kind in HEIGHTS:
            self.chart(kind, original[kind])
            self.assertEqual(original[kind], with_report[kind])

    def test_invalid_flags_and_output_protection(self):
        self.assertIn(FLAG, subprocess.check_output([BINARY, "--help"], text=True, timeout=10))
        prior = self.root / "prior.svg"
        prior.write_bytes(b"old chart")
        for kind in HEIGHTS:
            self.invoke(*self.primary, "--" + kind, prior, FLAG, "--force", code=2)
        for args in ((), ("--inspect",), ("--summary",), ("--error-ranges", "new"),
                     ("--png", "image"), ("--band-plot", "chart"), ("--compare", "table"),
                     ("--plot", "new", FLAG), ("--waveform", "new", "--error-gap", -1),
                     ("--plot", "new", "--error-limit", 2.01),
                     ("--plot", "new", "--check-error", 0, "--error-limit", 0)):
            with self.subTest(flags=args):
                self.invoke(*self.args, FLAG, *args, code=2)
        group = (*self.args, FLAG, "--summary", "--check-error", 0)
        self.invoke(*group, "--plot", prior, "--waveform", "new", code=1)
        self.invoke(*group, "--plot", prior, "--waveform", "./prior.svg", "--force", code=1)
        for path in (self.source, self.ref):
            self.invoke(*group, "--plot", prior, "--waveform", path, "--force", code=1)

    def test_malformed_reference_tail_stops_output_after_complete_windows(self):
        self.ref.write_bytes(recording(True, broken=True))
        args = (*self.args, "--compare-frames", "frames", "--plot", "old-chart")
        self.invoke(*args, "--quiet")
        for options in ((FLAG,), (FLAG, "--waveform", "new", "--summary", "--check-error", 0)):
            msg = self.invoke(*args, *options, "--force", code=1)
            self.assertIn(f"sample {OTHER + COUNT - 1}", msg)
        msg = self.invoke(*self.args, "--waveform", "new", FLAG, code=1)
        self.assertIn(f"sample {OTHER + COUNT - 1}", msg)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
