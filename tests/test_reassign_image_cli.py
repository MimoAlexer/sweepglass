"""Reassigned spectrogram rendering, option routing and companion exports."""

import base64
import json
import math
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zlib


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
FLAG = "--reassign-image"
CHARTS = ("png", "plot")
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
         "harmonics", "notes", "note-labels", "midi", "cues", "audio", "aligned-audio",
         "band-audio", "residual-audio", "noise-profile")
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


class ReassignedImageCliTests(unittest.TestCase):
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

    def invoke(self, *args, code=0):
        before = self.snapshot() if code or "--inspect" in args else None
        cmd = [BINARY, self.source, *args]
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

    def export(self, names, *args, summary=False):
        with tempfile.TemporaryDirectory(dir=self.root) as folder:
            paths = {name: Path(folder) / name for name in names}
            flags = [item for name, path in paths.items() for item in ("--" + name, path)]
            text = self.invoke(*args, *flags, "--summary" if summary else "--quiet")
            self.assertEqual(set(Path(folder).iterdir()), set(paths.values()))
            result = {name: path.read_bytes() for name, path in paths.items()}
            return (result, text) if summary else result

    def image(self, exports, reassigned=True):
        png, svg = exports["png"], exports["plot"]
        for private in (b"private_take_K77", b"private_chart_H23"):
            self.assertNotIn(private, png)
            self.assertNotIn(private, svg)
        root = ET.fromstring(svg)
        title = root.find("{*}title")
        self.assertIsNotNone(title)
        self.assertEqual("Reassigned" in "".join(title.itertext()), reassigned)
        images = list(root.iterfind(".//{*}image"))
        self.assertEqual(len(images), 1)
        url = images[0].get("{http://www.w3.org/1999/xlink}href")
        prefix, payload = url.split(",", 1)
        self.assertEqual(prefix, "data:image/png;base64")
        self.assertEqual(base64.b64decode(payload, validate=True), png)
        self.assertEqual(png[:8], b"\x89PNG\r\n\x1a\n")
        pos = 8
        description = None
        while pos < len(png):
            length, kind = struct.unpack_from(">I4s", png, pos)
            body = png[pos + 8:pos + 8 + length]
            self.assertEqual(struct.unpack_from(">I", png, pos + 8 + length)[0],
                             zlib.crc32(kind + body))
            pos += 12 + length
            if kind == b"tEXt" and body.startswith(b"Description\x00"):
                description = body
        self.assertIsNotNone(description)
        self.assertEqual(b"Reassigned" in description, reassigned)
        return root

    def test_inspection_standalone_images_and_pooling(self):
        for controls in (
            (),
            ("--start-sample", 37, "--end-sample", 405, "--min-hz", 224, "--max-hz", 224),
            ("--window", 256, "--hop", 95, "--max-width", 8, "--max-height", 16,
             "--log-frequency", "--min-hz", 90, "--max-hz", 2100, "--display-floor-db", -54),
        ):
            with self.subTest(options=controls):
                options = ("--fft", 512, "--channel", 1, *controls)
                normal = json.loads(self.invoke("--inspect", *options))
                self.assertNotIn("reassigned", normal["image"])
                planned = json.loads(self.invoke(FLAG, *options, "--inspect"))
                self.assertIs(planned["image"].pop("reassigned"), True)
                self.assertEqual(planned, normal)
                combined = self.export(CHARTS, *options, FLAG)
                self.image(combined)
                expected = planned["image"]
                self.assertEqual(struct.unpack_from(">II", combined["png"], 16),
                                 (expected["width"], expected["height"]))
                for name in CHARTS:
                    standalone = self.export((name,), FLAG, *options)
                    self.assertEqual(standalone[name], combined[name])

    def test_source_overlays_and_all_companion_exports_are_isolated(self):
        args = (*ANALYSIS, "--prominence-db", 0, "--mark-events", "--mark-onsets", "--mark-cues",
                "--noise-range", "0:4096", "--noise-estimator", "robust", "--copy-cues")
        self.assertEqual(len(set(PEERS)), 31)
        old, summary = self.export(PEERS, *args, summary=True)
        new, measured = self.export(PEERS, *args, FLAG, summary=True)
        self.assertEqual(summary, measured)
        self.assertTrue(json.loads(measured)["peaks"])
        for name in PEERS:
            if name not in CHARTS:
                self.assertEqual(new[name], old[name], name)
        before, after = self.image(old, False), self.image(new)
        for group in ("events", "onsets", "cues"):
            selector = f".//{{*}}g[@id='{group}']"
            orig = before.find(selector)
            self.assertGreater(int(orig.get("data-count")), 0)
            self.assertEqual(ET.tostring(after.find(selector)), ET.tostring(orig))
        traces = ".//{*}path[@data-track-id]"
        self.assertTrue(before.findall(traces))
        self.assertEqual([node.attrib for node in before.findall(traces)],
                         [node.attrib for node in after.findall(traces)])

    def test_image_and_csv_flags_are_independent(self):
        names = (*CHARTS, "peaks", "spectrum")
        args = (*GRID, "--phase", "--refine", "--prominence-db", 1)
        plain = self.export(names, *args)
        chart = self.export(names, *args, FLAG)
        table = self.export(names, *args, "--reassign")
        both = self.export(names, *args, "--reassign", FLAG)
        self.image(both)
        for name in CHARTS:
            self.assertEqual(plain[name], table[name])
            self.assertEqual(chart[name], both[name])
        for name in ("peaks", "spectrum"):
            self.assertEqual(chart[name], plain[name])
            self.assertEqual(table[name], both[name])
            self.assertNotIn(b"reassigned_", chart[name].splitlines()[0])
            self.assertTrue(both[name].splitlines()[0].endswith(
                b",reassigned_offset_samples,reassigned_time_s,reassigned_hz"))

    def test_peak_threshold_and_color_limits_act_independently(self):
        def render(threshold, display, channel=1):
            return self.export((*CHARTS, "peaks", "spectrum"), FLAG, "--reassign",
                               "--fft", 512, "--hop", 256, "--channel", channel,
                               "--floor-db", threshold, "--display-floor-db", display,
                               "--ceiling-db", -3)

        def raster(outputs):
            png = outputs["png"]
            span = bytearray()
            offset = 8
            while offset < len(png):
                size, kind = struct.unpack_from(">I4s", png, offset)
                if kind == b"IDAT":
                    span.extend(png[offset + 8:offset + 8 + size])
                offset += 12 + size
            return zlib.decompress(span)

        visible = render(-70, -65)
        excluded = render(-1, -65)
        recolored = render(-70, -15)
        silent = render(-70, -65, 2)
        self.assertIn(b"Reassigned | threshold -70 dBFS", visible["png"])
        self.assertIn(b"Reassigned | threshold -1 dBFS", excluded["png"])
        self.assertGreater(len(visible["peaks"].splitlines()), 1)
        self.assertEqual(len(excluded["peaks"].splitlines()), 1)
        self.assertTrue(all(line.endswith(b",,,") for line in excluded["spectrum"].splitlines()[1:]))
        self.assertEqual(raster(excluded), raster(silent))
        self.assertNotEqual(raster(visible), raster(excluded))
        self.assertNotEqual(raster(visible), raster(recolored))
        for name in ("peaks", "spectrum"):
            self.assertEqual(visible[name], recolored[name])

    def test_help_requirements_and_file_conflicts(self):
        def help_text(*args):
            return subprocess.check_output([BINARY, "--help", *args], timeout=10)

        self.assertIn(FLAG.encode(), help_text())
        self.assertEqual(help_text(FLAG), help_text("display"))
        for args in (
            (), ("--summary",), ("--spectrum", "s", "--reassign"), ("--peaks", "p"),
            ("--waveform", "w"), ("--band-plot", "b"), ("--png", "i", FLAG),
            ("--png", "i", "--reassign"), ("--inspect", "--reassign"),
            ("--inspect", "--png", "i"), ("--plot", "p", "--display-floor-db", 0),
        ):
            with self.subTest(args=args):
                self.invoke(*args, FLAG, code=2)
        prior = self.root / "old.png"
        prior.write_bytes(b"keep this image")
        self.invoke(FLAG, "--png", prior, "--plot", "new", code=1)
        self.invoke(FLAG, "--png", prior, "--plot", "./old.png", "--force", code=1)
        self.invoke(FLAG, "--plot", self.source, "--force", "--summary", code=1)
        self.invoke(FLAG, "--plot", "absent/new", "--png", prior, "--force", code=1)
        self.invoke(FLAG, "--png", prior, "--force", "--quiet")
        self.assertIn(b"Reassigned", prior.read_bytes())


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
