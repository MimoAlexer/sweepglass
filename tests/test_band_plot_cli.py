"""Exercise stand-alone and combined fractional-octave SVG exports."""

import csv
import json
import math
import os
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
SVG = "{http://www.w3.org/2000/svg}"
GRID = ("--fft", 256, "--window", 128, "--hop", 43)
CROP = ("--start-sample", 31, "--end-sample", 796)
PEERS = ("png", "plot", "peaks", "tracks", "features", "spectrum", "psd", "pitch",
         "events", "labels", "stereo", "coherence", "channel-stats", "audio",
         "band-audio", "waveform", "envelope", "delay", "aligned-audio", "bands")


class BandPlotCliTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="private_run_J49 ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "private_take_C76 <L & R>.wav"
        self.chart = self.root / "private_graph_P71.svg"
        self.table = self.root / "private_table_Q28.csv"
        pcm = bytearray()
        # The second channel is silent, exercising empty levels on demand.
        for i in range(960):
            gain = 12000 if i < 500 else 1600
            value = 200 + round(gain * math.sin(math.tau * i / 16)) + (i * 23 % 97) - 48
            pcm.extend(struct.pack("<hh", value, 0))
        with wave.open(str(self.source), "wb") as stream:
            stream.setnchannels(2)
            stream.setsampwidth(2)
            stream.setframerate(16000)
            stream.writeframes(pcm)

    def snapshot(self):
        return {p.name: (p.lstat().st_ino, p.lstat().st_mtime_ns,
                         os.readlink(p) if p.is_symlink() else p.read_bytes())
                for p in self.root.iterdir()}

    def invoke(self, *args, code=0):
        before = self.snapshot() if code or "--inspect" in args else None
        command = [BINARY, self.source, *GRID, *args]
        p = subprocess.run(list(map(str, command)), cwd=self.root, capture_output=True,
                           text=True, timeout=12)
        self.assertEqual(p.returncode, code, f"{command!r}\n{p.stderr}")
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

    def check_svg(self):
        text = self.chart.read_text(encoding="utf-8")
        for marker in ("private_take_C76", "private_run_J49", "private_graph_P71",
                       "private_table_Q28", ".sweepglass-"):
            self.assertNotIn(marker, text)
        self.assertNotRegex(text.lower(), r"<!doctype|<!entity|<\?xml-stylesheet|@import")
        root = ET.fromstring(text)
        self.assertEqual(root.tag, SVG + "svg")
        self.assertEqual((root.get("width"), root.get("height")), ("1440", "780"))
        self.assertEqual(root.get("role"), "img")
        self.assertEqual(root.get("aria-labelledby", "").split(), ["title", "description"])
        for tag, key in (("title", "title"), ("desc", "description")):
            node = root.find(SVG + tag)
            self.assertIsNotNone(node)
            self.assertEqual(node.get("id"), key)
            self.assertTrue("".join(node.itertext()).strip())
        identifiers = [node.get("id") for node in root.iter() if "id" in node.attrib]
        ids = set(identifiers)
        self.assertEqual(len(ids), len(identifiers), "duplicate SVG identifiers")
        fragments = {"#" + key for key in ids}
        for node in root.iter():
            tag = node.tag.rsplit("}", 1)[-1].lower()
            self.assertNotIn(tag, {"script", "foreignobject", "audio", "video", "iframe"})
            for key, value in node.attrib.items():
                name = key.rsplit("}", 1)[-1].lower()
                self.assertFalse(name.startswith("on"), key)
                if name in ("src", "href", "base"):
                    if not (tag == "image" and value.startswith("data:image/png;base64,")):
                        self.assertIn(value, fragments)
                if name in ("aria-labelledby", "aria-describedby"):
                    self.assertTrue(value.split())
                    self.assertTrue(set(value.split()) <= ids, value)
        for ref in re.findall(r"url\s*\(([^)]*)\)", text, flags=re.IGNORECASE):
            self.assertIn(ref.strip(" \r\n\t'\""), fragments)

    def test_display_help_and_standalone_accessible_private_svg(self):
        def help_page(topic):
            return subprocess.check_output([BINARY, "--help", topic], text=True, timeout=10)

        display = help_page("display")
        self.assertIn("--band-plot", display)
        for alias in ("--band-plot", "band-plot"):
            self.assertEqual(help_page(alias), display)
        summary = self.invoke(*CROP, "--band-plot", self.chart)
        self.assertIn(self.chart.name, summary)
        self.assertEqual(set(self.root.iterdir()), {self.source, self.chart})
        self.check_svg()
        original = self.chart.read_bytes()
        self.source = self.source.rename(self.root / "another recording.wav")
        self.chart = self.root / "another plot.svg"
        self.invoke("--bands-per-octave", 3, *CROP, "--band-plot", self.chart, "--quiet")
        self.assertEqual(self.chart.read_bytes(), original)

    def test_independent_resolution_crop_and_silent_singleton_controls(self):
        for divisions, options in (
            (1, ("--max-hz", 0, "--channel", 2)),
            (3, ("--min-hz", 1000, "--max-hz", 1000, "--channel", 1)),
            (6, ("--min-hz", 8000, "--end-sample", 1)),
            (12, (*CROP, "--min-hz", 130, "--max-hz", 3500)),
            (24, (*CROP, "--channel", 2, "--floor-db", -240)),
        ):
            with self.subTest(divisions=divisions):
                args = (*options, "--bands-per-octave", divisions)
                plan = json.loads(self.invoke("--inspect", *args))
                self.invoke(*args, "--band-plot", self.chart, "--quiet")
                self.check_svg()
                before = self.chart.read_bytes()
                self.invoke(*args, "--band-plot", self.chart, "--bands", self.table,
                            "--force", "--quiet")
                self.assertEqual(self.chart.read_bytes(), before)
                with self.table.open(encoding="ascii", newline="") as stream:
                    self.assertEqual(len(list(csv.DictReader(stream))), plan["csv"]["band_rows"])
                self.chart.unlink()
                self.table.unlink()

    def test_display_floor_changes_the_chart_but_not_band_measurements(self):
        common = (*CROP, "--channel", 1, "--band-plot", self.chart, "--bands", self.table,
                  "--bands-per-octave", 6, "--quiet")
        self.invoke(*common, "--floor-db", -120)
        low = self.chart.read_bytes()
        measurements = self.table.read_bytes()
        self.invoke(*common, "--floor-db", -30, "--force")
        self.assertNotEqual(self.chart.read_bytes(), low)
        self.assertEqual(self.table.read_bytes(), measurements)
        self.check_svg()

    def test_all_exports_preserve_independent_display_settings_and_tables(self):
        # Log scaling and raster pooling are for the spectrogram. They must
        # not remove DC or change the separately requested band chart.
        selection = (*CROP, "--pair", "2,1", "--channel", "side", "--max-hz", 4827,
                     "--bands-per-octave", 6, "--floor-db", -72, "--quiet")
        self.invoke(*selection, "--band-plot", self.chart)
        chart = self.chart.read_bytes()
        self.chart.unlink()
        paths = {name: self.root / ("peer." + name) for name in PEERS}
        outputs = [item for name, path in paths.items() for item in ("--" + name, path)]
        grouped = (*selection, *outputs, "--max-lag", 9, "--lag-samples", -3, "--invert-right",
                   "--top", 3, "--phase", "--refine", "--overlay-tracks", 2, "--event-db", -40,
                   "--prominence-db", 4, "--peak-spacing-hz", 125, "--mark-events",
                   "--band-gain-db", -6, "--log-frequency", "--max-width", 7,
                   "--max-height", 12, "--columns", 19)
        self.invoke(*grouped)
        baseline = {name: path.read_bytes() for name, path in paths.items()}
        for path in paths.values():
            path.unlink()
        self.invoke("--band-plot", self.chart, *grouped)
        self.check_svg()
        self.assertEqual(self.chart.read_bytes(), chart)
        for name, path in paths.items():
            self.assertEqual(path.read_bytes(), baseline[name], name)
        self.assertEqual(set(self.root.iterdir()), {self.source, self.chart, *paths.values()})

    def test_unrelated_controls_still_require_their_own_consumers(self):
        self.chart.write_bytes(b"earlier chart")
        for args in (("--band-plot",), ("--band-plot", ""), ("--band-plot", "--quiet"),
                     ("--band-plot", "a", "--band-plot", "b"), ("--band-plot", "a", "--inspect"),
                     ("--inspect", "--band-plot", "a"), ("--band-plot", "a", "--bands-per-octave"),
                     ("--plot", "a", "--bands-per-octave", 6)):
            with self.subTest(args=args):
                self.invoke(*args, code=2)
        for flags in (("--bands-per-octave", 2), ("--bands-per-octave", 3, "--bands-per-octave", 6),
                      ("--floor-db", 0), ("--floor-db", -241), ("--max-width", 7),
                      ("--max-height", 12), ("--log-frequency",), ("--columns", 10),
                      ("--overlay-tracks", 2), ("--overlay-tracks", 2, "--tracks", "tracks.csv"),
                      ("--mark-events",), ("--mark-events", "--events", "events.csv"),
                      ("--event-db", -40), ("--phase",), ("--refine",), ("--prominence-db", 2),
                      ("--peak-spacing-hz", 3), ("--band-gain-db", -12)):
            with self.subTest(flags=flags):
                self.invoke("--force", "--quiet", "--band-plot", self.chart, *flags, code=2)

    def test_output_protection_applies_to_every_other_format(self):
        self.chart.write_bytes(b"previous chart")
        error = self.invoke("--band-plot", self.chart, "--bands", self.table, "--quiet", code=1)
        self.assertIn(self.chart.name, error)
        self.invoke("--band-plot", self.source, "--force", "--plot", "new.svg", code=1)
        self.invoke("--band-plot", "missing/new.svg", "--png", self.chart, "--force", code=1)
        for name in PEERS:
            with self.subTest(output=name):
                self.invoke("--force", "--band-plot", "same", "--" + name, "./same", code=1)
        original = self.source.read_bytes()
        self.invoke("--force", "--band-plot", self.chart, "--quiet")
        self.check_svg()
        self.assertEqual(self.source.read_bytes(), original)

    def test_force_still_protects_input_and_peer_aliases(self):
        self.table.write_bytes(b"prior table")
        for kind, path in (("hard", self.source), ("hard", self.table),
                           ("symbolic", self.source), ("symbolic", self.root / "missing")):
            with self.subTest(kind=kind, target=path.name):
                try:
                    if kind == "hard":
                        os.link(path, self.chart)
                    else:
                        self.chart.symlink_to(path.name)
                except (OSError, NotImplementedError) as error:
                    self.skipTest(f"{kind} links unavailable: {error}")
                self.invoke("--force", "--band-plot", self.chart, "--bands", self.table, code=1)
                self.chart.unlink()


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
