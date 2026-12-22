"""Standalone and grouped loudness SVG exports through the public executable."""

import json
from pathlib import Path
import re
import struct
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
PLOT = "loudness-plot"
FLAG = "--" + PLOT
SVG = "{http://www.w3.org/2000/svg}"
RATE, START = 8003, 29
COUNT = 5 * RATE + 17
PEERS = ("png", "plot", "peaks", "tracks", "features", "spectrum", "psd", "pitch",
         "events", "labels", "stereo", "coherence", "channel-stats", "waveform",
         "envelope", "delay", "bands", "band-plot", "flux", "onsets", "onset-labels",
         "harmonics", "notes", "note-labels", "midi", "cues", "audio", "aligned-audio",
         "noise-profile", "band-audio", "residual-audio", "float-audio", "matrix", "complex-matrix", "npz",
         "compare", "compare-frames", "pair-audio", "difference-audio", "compare-summary",
         "error-ranges", "error-labels", "loudness-history", "loudness")


def recording(rate=RATE, broken=False):
    # The primary crop contains opposite channels at five different levels.
    # The prefix does not cancel, making any leak into --channel mix visible.
    if broken:
        fmt = struct.pack("<HHIIHH", 3, 2, rate, rate * 8, 8, 32)
        data = struct.pack("<ff", .5, .5) * (START + COUNT - 1)
        data += struct.pack("<ff", .5, float("nan"))
    else:
        fmt = struct.pack("<HHIIHH", 1, 2, rate, rate * 4, 4, 16)
        data = struct.pack("<hh", 16384, 16384) * START
        for level in (1200, 900, 500, 6000, 10000):
            block = b"".join(struct.pack("<hh", k * level, -k * level)
                             for k in (0, 1, 2, 1, 0, -1, -2, -1))
            data += (block * (RATE // 8 + 1))[:4 * RATE]
        data += bytes(4 * 17)
    body = b"WAVEfmt " + struct.pack("<I", len(fmt)) + fmt + struct.pack("<4sI", b"data", len(data)) + data
    return b"RIFF" + struct.pack("<I", len(body)) + body


class LoudnessSvgCliTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="private_room_E54 ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "session_L51 <A&B>.wav"
        self.source.write_bytes(recording())
        self.crop = ("--start-sample", START)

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

    def plot(self, *args):
        return self.export((PLOT,), *self.crop, *args, "--quiet")[1][PLOT]

    def check_chart(self, data, momentary=True, short=True, message=None):
        text = data.decode("utf-8")
        for token in ("private_room_E54", "session_L51", "private_plot_C73", ".sweepglass-"):
            self.assertNotIn(token, text)
        self.assertNotRegex(text.lower(), r"<!doctype|<!entity|<\?xml-stylesheet|@import")
        root = ET.fromstring(data)
        self.assertEqual(root.tag, SVG + "svg")
        self.assertEqual((root.get("width"), root.get("height")), ("1440", "720"))
        self.assertEqual(root.get("viewBox"), "0 0 1440 720")
        self.assertEqual(root.get("role"), "img")
        self.assertEqual(root.get("aria-labelledby", "").split(), ["title", "description"])
        nodes = [node for node in root.iter() if "id" in node.attrib]
        by_id = {node.get("id"): node for node in nodes}
        self.assertEqual(len(nodes), len(by_id))
        for tag, key in (("title", "title"), ("desc", "description")):
            self.assertIs(root.find(SVG + tag), by_id[key])
            self.assertTrue("".join(by_id[key].itertext()).strip())
        self.assertIn("loudness", "".join(by_id["title"].itertext()).lower())
        fragments = {"#" + key for key in by_id}
        for node in root.iter():
            tag = node.tag.rsplit("}", 1)[-1].lower()
            self.assertNotIn(tag, {"script", "foreignobject", "audio", "video", "iframe", "animate", "set"})
            for key, value in node.attrib.items():
                name = key.rsplit("}", 1)[-1].lower()
                self.assertFalse(name.startswith("on"), key)
                if name in ("src", "href", "base"):
                    self.assertIn(value, fragments)
        for target in re.findall(r"url\(([^)]+)\)", text, re.IGNORECASE):
            self.assertIn(target.strip(" '\""), fragments)
        if momentary or short:
            self.assertEqual(by_id["levels"].tag, SVG + "g")
        for name, present in (("momentary", momentary), ("short-term", short)):
            self.assertEqual(name in by_id, present, name)
            if present:
                self.assertEqual(by_id[name].tag, SVG + "path")
                self.assertTrue(by_id[name].get("d", "").strip())
        for name in ("integrated", "gate"):
            self.assertEqual(name in by_id, momentary, name)
        if message:
            self.assertEqual(by_id["empty"].tag, SVG + "text")
            self.assertIn(message, "".join(by_id["empty"].itertext()))
        else:
            self.assertNotIn("empty", by_id)

    def test_single_chart_accessibility_modes_and_column_controls(self):
        path = self.root / "private_plot_C73.svg"
        args = (*self.crop, "--channel", 1, FLAG, path)
        self.assertIn(path.name.encode(), self.invoke(*args))
        default = path.read_bytes()
        self.check_chart(default)
        self.assertEqual(default, self.plot("--channel", 1, "--columns", 1152))
        for columns in (1, 13, 16384):
            self.check_chart(self.plot("--channel", 1, "--columns", columns))
        for mode in ("pair", "program"):
            flags = ("--loudness-mode", mode, "--channel", "mid")
            if mode == "pair":
                flags += ("--pair", "2,1")
            solo = self.plot(*flags)
            self.check_chart(solo)
            _, grouped = self.export((PLOT, "loudness", "loudness-history"), *self.crop, *flags,
                                     "--loudness-range", "--quiet")
            self.assertEqual(solo, grouped[PLOT])
            self.assertEqual(json.loads(grouped["loudness"])["channel"], mode)

    def test_visible_empty_states_and_momentary_only(self):
        for n in (1, (4 * RATE) // 10):
            self.check_chart(self.plot("--channel", 1, "--end-sample", START + n),
                             False, False, "No complete 400 ms window")
        for n in ((4 * RATE + 9) // 10, 3 * RATE - 1):
            self.check_chart(self.plot("--channel", 1, "--end-sample", START + n), short=False)
        self.check_chart(self.plot("--channel", 1, "--end-sample", START + 3 * RATE))
        self.check_chart(self.plot("--channel", "mix"), False, False, "No measurable level")

    def test_all_prior_files_unchanged_and_exit_three_still_publishes_chart(self):
        reference = self.root / "other.wav"
        reference.write_bytes(recording())
        signal = ("--channel", "side", "--columns", 12)
        solo = self.plot(*signal)
        args = (*self.crop, *signal, "--summary", "--loudness-range",
                "--fft", 1024, "--hop", 512, "--min-hz", 875, "--max-hz", 1125,
                "--noise-range", "29:4096", "--fundamental-hz", 250,
                "--max-width", 6, "--max-height", 9, "--reference", reference,
                "--check-error", .01, "--error-gap", 2, "--embed-cues", "errors",
                "--mark-errors", "--mark-events", "--mark-onsets", "--mark-cues")
        first, plain = self.export(PEERS, *args, code=3)
        second, augmented = self.export((*PEERS, PLOT), *args, code=3)
        self.assertEqual(second, first)
        self.assertEqual(augmented.pop(PLOT), solo)
        for name, data in plain.items():
            self.assertEqual(augmented[name], data, name)

    def test_option_validation_aliases_and_existing_destinations(self):
        self.assertIn(FLAG, subprocess.check_output([BINARY, "--help"], text=True, timeout=10))
        old = self.root / "old.svg"
        old.write_bytes(b"keep chart")
        for args in ((), ("",), ("plot", FLAG, "again"), ("plot", "--inspect"),
                     ("plot", "--loudness-range"), ("plot", "--loudness-range", "--loudness-history", "table"),
                     ("plot", "--columns", 0), ("plot", "--columns", 16385), ("plot", "--columns", 1.5),
                     ("plot", "--loudness-mode", "stereo"), ("plot", "--max-width", 8),
                     ("plot", "--mark-onsets"), ("plot", "--mark-events"), ("plot", "--mark-cues")):
            with self.subTest(flags=args):
                self.invoke(FLAG, *args, code=2)
        self.invoke(FLAG, old, "--loudness", "table", code=1)
        self.invoke(FLAG, self.source, "--force", code=1)
        for option in ("--loudness", "--loudness-history", "--plot", "--waveform"):
            self.invoke(FLAG, old, option, "./old.svg", "--force", code=1)
        self.invoke(FLAG, old, "--force", "--loudness", "missing/path", "--summary", code=1)
        self.source.write_bytes(recording(rate=7999))
        self.invoke(FLAG, old, "--force", "--features", "new", code=2)

    def test_invalid_float_tail_does_not_publish(self):
        self.source.write_bytes(recording(broken=True))
        args = (*self.crop, "--allow-float", "--fft", 1024, "--hop", 512, "--channel", 1)
        self.invoke(*args, "--features", "frames", "--quiet")
        old = self.root / "old.svg"
        old.write_bytes(b"old chart")
        for other in ((), ("--summary", "--features", "frames", "--loudness", "report")):
            msg = self.invoke(*args, FLAG, old, "--force", *other, code=1)
            self.assertIn(f"sample {START + COUNT - 1}", msg)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
