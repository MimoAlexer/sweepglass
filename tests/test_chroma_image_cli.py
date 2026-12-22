"""Chroma image exports, accessible marker strips and isolation from other plots."""

import base64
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
IMAGES = ("chroma-png", "chroma-plot")
SVG = "{http://www.w3.org/2000/svg}"
STRIPS = ("events", "onsets", "errors", "cues")
RATE, START, OTHER, COUNT = 8000, 21, 33, 4456
EDITS = {0: .125, 1: -.25, 2: .5, 5: .375, 9: -.5, 4094: .25, 4097: -.5, 4455: .375}
PEERS = ("png", "plot", "peaks", "tracks", "features", "spectrum", "psd", "pitch",
         "events", "labels", "stereo", "coherence", "channel-stats", "waveform",
         "envelope", "delay", "bands", "band-plot", "flux", "onsets", "onset-labels",
         "harmonics", "notes", "note-labels", "midi", "cues", "audio", "aligned-audio",
         "noise-profile", "band-audio", "residual-audio", "float-audio", "matrix", "complex-matrix", "npz",
         "compare", "compare-frames", "pair-audio", "difference-audio", "compare-summary",
         "error-ranges", "error-labels", "loudness", "loudness-history", "loudness-plot", "true-peaks",
         "normalized-audio", "mel", "mfcc", "mel-png", "mel-plot", "mfcc-deltas", "features-npz", "chroma")


def recording(reference=False, broken=False):
    # Edits at 4097 and 4455 are outside every complete STFT window. A
    # malformed final reference sample must still stop a marks-only run.
    start = OTHER if reference else START
    data = bytearray()
    for n in range(-start, COUNT):
        value = (0, .125, .25, .125, 0, -.125, -.25, -.125)[n % 8] if n // 1024 in (0, 2) else 0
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


class ChromaImageCliTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="private_chroma_Y45 ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / "input_Q45.wav"
        self.ref = self.root / "reference_K63.wav"
        self.source.write_bytes(recording())
        self.ref.write_bytes(recording(True))
        self.primary = ("--channel", 2, "--start-sample", START, "--window", 1024, "--fft", 2048, "--hop", 512)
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

    def chart(self, files, **counts):
        data = files["chroma-plot"]
        png = files["chroma-png"]
        for name in (b"private_chroma_Y45", b"input_Q45", b"reference_K63", b".sweepglass-"):
            self.assertNotIn(name, data)
            self.assertNotIn(name, png)
        text = data.decode("utf-8")
        self.assertNotRegex(text.lower(), r"<!doctype|<!entity|<\?xml-stylesheet|@import")
        root = ET.fromstring(data)
        height = 840 + len(counts) * 72
        self.assertEqual(root.tag, SVG + "svg")
        self.assertEqual((root.get("width"), root.get("height")), ("1440", str(height)))
        self.assertEqual(root.get("viewBox"), f"0 0 1440 {height}")
        self.assertEqual(root.get("role"), "img")
        self.assertEqual(root.get("aria-labelledby", "").split(), ["title", "description"])
        for tag, key in (("title", "title"), ("desc", "description")):
            element = root.find(SVG + tag)
            self.assertIsNotNone(element)
            self.assertEqual(element.get("id"), key)
            self.assertTrue("".join(element.itertext()).strip())
        self.assertIn("Chromagram", "".join(root.find(SVG + "title").itertext()))
        self.assertIn("pitch class", "".join(root.find(SVG + "desc").itertext()).lower().replace("-", " "))
        labels = [node for node in root.iter() if "data-class" in node.attrib]
        self.assertEqual(len(labels), 12)
        by_class = {int(node.get("data-class")): "".join(node.itertext()).strip() for node in labels}
        self.assertEqual(sorted(by_class), list(range(12)))
        self.assertEqual([by_class[i] for i in range(12)],
                         "C C# D D# E F F# G G# A A# B".split())
        ids = [el.get("id") for el in root.iter() if "id" in el.attrib]
        self.assertEqual(len(ids), len(set(ids)))
        images = []
        for el in root.iter():
            tag = el.tag.rsplit("}", 1)[-1].lower()
            self.assertNotIn(tag, {"script", "foreignobject", "video", "audio", "iframe"})
            for key, value in el.attrib.items():
                name = key.rsplit("}", 1)[-1].lower()
                self.assertFalse(name.startswith("on"), name)
                if name in ("href", "src", "base"):
                    if tag == "image" and value.startswith("data:image/png;base64,"):
                        images.append(base64.b64decode(value.split(",", 1)[1], validate=True))
                    else:
                        self.assertTrue(value.startswith("#") and value[1:] in ids)
        self.assertEqual(images, [png])
        for target in re.findall(r"url\(([^)]+)\)", text, re.IGNORECASE):
            self.assertIn(target.strip(" '\""), {"#" + key for key in ids})
        groups = [el for el in root.iter(SVG + "g") if el.get("id") in STRIPS]
        self.assertEqual([el.get("id") for el in groups], [k for k in STRIPS if k in counts])
        for el in groups:
            self.assertEqual(el.get("data-count"), str(counts[el.get("id")]))

    def test_standalone_plots_and_plans_keep_all_twelve_classes(self):
        for options, width in (((), 7), (("--max-width", 3, "--max-height", 12), 3),
                               (("--end-sample", START + 1), 1), (("--max-hz", 0), 7)):
            args = (*self.primary, *options)
            before = self.snapshot()
            plan = json.loads(self.invoke(*args, "--inspect"))["chroma_image"]
            self.assertEqual(self.snapshot(), before)
            self.assertEqual(plan, dict(width=width, height=12, pixel_count=12 * width, fits_limits=True))
            _, files = self.export(IMAGES, *args, "--quiet")
            png = files["chroma-png"]
            self.assertEqual(png[:8], b"\x89PNG\r\n\x1a\n")
            self.assertEqual(struct.unpack_from(">II", png, 16), (width, 12))
            self.chart(files)
            for name in IMAGES:
                _, solo = self.export((name,), *args, "--quiet")
                self.assertEqual(files[name], solo[name])
        _, default = self.export(IMAGES, *self.primary, "--quiet")
        _, tuned = self.export(IMAGES, *self.primary, "--a4-hz", 440, "--quiet")
        self.assertEqual(tuned, default)
        _, shifted = self.export(IMAGES, *self.primary, "--a4-hz", 500, "--quiet")
        self.assertNotEqual(shifted["chroma-png"], default["chroma-png"])
        self.chart(shifted)

    def test_low_height_caps_only_block_requested_chromagrams(self):
        old = self.root / "existing.png"
        old.write_bytes(b"existing")
        for cap in (1, 11):
            opts = (*self.primary, "--max-height", cap, "--max-width", 3)
            info = json.loads(self.invoke(*opts, "--inspect"))
            self.assertEqual(info["chroma_image"], dict(width=3, height=12, pixel_count=36, fits_limits=False))
            self.assertIs(info["mel_image"]["fits_limits"], True)
            _, files = self.export(("chroma", "mel-png", "png"), *opts, "--quiet")
            self.assertEqual(len(files["chroma"].splitlines()) - 1, info["csv"]["chroma_rows"])
            for name in IMAGES:
                self.invoke(*opts, "--" + name, old, "--force", "--mel-png", "new", "--summary", code=2)
        self.invoke(*self.primary, "--inspect", "--a4-hz", 440, code=2)

    def test_marks_are_independent_consumers_and_leave_the_raster_alone(self):
        _, base = self.export(IMAGES, *self.primary, "--quiet")
        for kind, count, settings in (("events", 2, ("--event-db", -50)),
                                      ("onsets", 1, ("--onset-db", -50)),
                                      ("cues", 3, ()), ("errors", 4, ("--error-limit", .125, "--error-gap", 2))):
            args = self.args if kind == "errors" else self.primary
            _, chart = self.export(("chroma-plot",), *args, "--mark-" + kind, *settings, "--quiet")
            self.chart({**base, **chart}, **{kind: count})
        _, quiet = self.export(IMAGES, *self.args, "--mark-errors", "--check-error", .5, "--quiet")
        self.chart(quiet, errors=0)
        self.assertEqual(quiet["chroma-png"], base["chroma-png"])

    def test_all_previous_exports_and_ordinary_image_options_stay_independent(self):
        common = (*self.args, "--a4-hz", 442, "--max-width", 3, "--max-height", 12,
                  "--floor-db", -65, "--display-floor-db", -92, "--ceiling-db", -5,
                  "--mark-cues", "--mark-onsets", "--mark-errors", "--mark-events",
                  "--check-error", .125, "--error-gap", 2, "--onset-db", -50)
        _, solo = self.export(IMAGES, *common, "--quiet", code=3)
        self.chart(solo, events=2, onsets=1, errors=4, cues=3)
        args = (*common, "--summary", "--loudness-range", "--target-lufs", -23,
                "--fundamental-hz", 250, "--noise-range", "0:2048", "--columns", 16,
                "--log-frequency", "--reassign-image", "--overlay-tracks", 2, "--phase", "--mel-bands", 19)
        first, plain = self.export(PEERS, *args, code=3)
        second, full = self.export((*PEERS, *IMAGES), *args, code=3)
        self.assertEqual(first, second)
        for name, data in {**plain, **solo}.items():
            self.assertEqual(full[name], data, name)

    def test_validation_existing_paths_and_aliases(self):
        help_text = subprocess.check_output([BINARY, "--help"], text=True, timeout=10)
        old = self.root / "old.svg"
        old.write_bytes(b"prior chart")
        for name in IMAGES:
            flag = "--" + name
            self.assertIn(flag, help_text)
            for flags in ((), ("",), ("a", flag, "b"), ("a", "--inspect"),
                          ("a", "--log-frequency"), ("a", "--reassign-image"),
                          ("a", "--overlay-tracks", 1), ("a", "--max-width", 0),
                          ("a", "--max-height", 11), ("a", "--mel-bands", 19),
                          ("a", "--a4-hz", 0), ("a", "--a4-hz", "inf"), ("a", "--pitch-low", 90),
                          ("a", "--display-floor-db", -3, "--ceiling-db", -3),
                          ("a", "--mfcc-count", 4)):
                self.invoke(flag, *flags, code=2)
            self.invoke(flag, old, "--chroma", "new", code=1)
            self.invoke(flag, self.source, "--force", code=1)
            for other in ("--png", "--mel-png", "--plot", "--chroma"):
                self.invoke(flag, old, other, "./old.svg", "--force", code=1)
        for kind in STRIPS:
            args = self.args if kind == "errors" else self.primary
            self.invoke(*args, "--chroma-png", "new", "--mark-" + kind, code=2)
        self.invoke("--chroma-plot", "new", "--mark-errors", code=2)
        self.invoke("--chroma-plot", old, "--chroma-png", "./old.svg", "--force", code=1)
        self.invoke(*self.args, "--mark-errors", "--chroma-plot", self.ref, "--force", code=1)
        self.ref.write_bytes(recording(True, broken=True))
        problem = self.invoke(*self.args, "--mark-errors", "--chroma-plot", old, "--force", "--summary",
                              "--chroma-png", "new", "--check-error", 0, code=1)
        self.assertIn(f"sample {OTHER + COUNT - 1}", problem)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
