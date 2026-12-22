"""Display-only dB limits must not change the analysis threshold."""

import csv
import io
import json
import math
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
import wave


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
LOW, HIGH = "--display-floor-db", "--ceiling-db"
CHARTS = ("png", "plot", "band-plot")
PEERS = ("peaks", "tracks", "features", "spectrum", "psd", "pitch", "events", "labels",
         "stereo", "coherence", "channel-stats", "audio", "band-audio", "waveform",
         "envelope", "delay", "aligned-audio", "bands", "flux", "onsets", "onset-labels",
         "harmonics")
GRID = ("--fft", 128, "--hop", 43, "--channel", 1)


class DisplayLevelsCliTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="sweepglass display ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "level reference.wav"
        # Three tones span the two peak thresholds used below.
        data = bytearray()
        for i in range(640):
            t = math.tau * i / 16
            left = 16000 * math.sin(t) + 3200 * math.sin(2 * t) + 512 * math.sin(3 * t)
            data.extend(struct.pack("<hh", round(left), round(4096 * math.cos(t))))
        with wave.open(str(self.source), "wb") as wav:
            wav.setnchannels(2)
            wav.setsampwidth(2)
            wav.setframerate(8192)
            wav.writeframes(data)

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

    def test_help_and_read_only_range_plans(self):
        help_text = subprocess.check_output([BINARY, "--help"], text=True, timeout=10)
        for name in (LOW, HIGH, "--floor-db"):
            self.assertIn(name, help_text)
        for options, expected in (
            ((), (-90, 0)), (("--floor-db", -53.5), (-53.5, 0)),
            ((LOW, -240), (-240, 0)), ((HIGH, -25.5), (-90, -25.5)),
            ((LOW, -1e-300, HIGH, "-0"), (-1e-300, 0)),
            ((HIGH, -80, "--floor-db", -25, LOW, -120.25), (-120.25, -80)),
            ((LOW, -120.25, "--floor-db", -25, HIGH, -80), (-120.25, -80)),
        ):
            with self.subTest(options=options):
                image = json.loads(self.invoke("--inspect", *GRID, *options))["image"]
                self.assertEqual((image["floor_db"], image["ceiling_db"]), expected)

    def test_defaults_negative_zero_and_standalone_consumers(self):
        for threshold in ((), ("--floor-db", -72.5)):
            floor = threshold[-1] if threshold else -90
            normal = self.export(CHARTS, *GRID, *threshold)
            for zero in ("0", "-0.0"):
                explicit = self.export(CHARTS, *GRID, *threshold, LOW, floor, HIGH, zero)
                self.assertEqual(explicit, normal)
        custom = (HIGH, -12.5, LOW, -55.75)
        combined = self.export(CHARTS, *GRID, *custom)
        for kind in CHARTS:
            with self.subTest(kind=kind):
                self.assertEqual(self.export((kind,), *GRID, *custom)[kind], combined[kind])
                self.assertNotEqual(combined[kind], normal[kind])

    def test_analysis_floor_can_cross_a_fixed_display_ceiling(self):
        formats = (*CHARTS, "peaks", "tracks")
        visible = (LOW, -70.125, HIGH, -18.75)
        low = self.export(formats, *GRID, "--floor-db", -45, *visible)
        high = self.export(formats, *GRID, *visible, "--floor-db", -12)
        for kind in CHARTS:
            self.assertEqual(high[kind], low[kind], kind)
        for name in ("peaks", "tracks"):
            for outputs, expected in ((low, {8, 16, 24}), (high, {8})):
                rows = csv.DictReader(io.StringIO(outputs[name].decode("ascii")))
                self.assertEqual({int(row["bin"]) for row in rows}, expected, name)

    def test_display_limits_do_not_affect_any_companion_exports(self):
        options = (*GRID, "--floor-db", -45, "--top", 3, "--phase", "--refine",
                   "--prominence-db", 0, "--peak-spacing-hz", 125, "--overlay-tracks", 3,
                   "--max-width", 6, "--max-height", 13, "--log-frequency",
                   "--event-db", -40, "--mark-events", "--onset-db", -50, "--mark-onsets",
                   "--fundamental-hz", 512, "--bands-per-octave", 6, "--lag-samples", -3)
        formats = (*CHARTS, *PEERS)
        normal = self.export(formats, *options)
        changed = self.export(formats, *options, LOW, -23.75, HIGH, -8.25)
        for name in PEERS:
            self.assertEqual(changed[name], normal[name], name)
        for name in CHARTS:
            self.assertNotEqual(changed[name], normal[name], name)

    def test_unrelated_outputs_do_not_enable_display_controls(self):
        for flag, level in ((LOW, -85), (HIGH, -12)):
            for name in PEERS:
                with self.subTest(flag=flag, output=name):
                    extra = ("--fundamental-hz", 512) if name == "harmonics" else ()
                    self.invoke(*GRID, "--" + name, "new", *extra, flag, level, code=2)

    def test_bad_intervals_and_file_conflicts_leave_exports_intact(self):
        target = self.root / "prior image.png"
        target.write_bytes(b"previous image")
        for flag in (LOW, HIGH):
            self.invoke("--png", "new", flag, code=2)
            self.invoke("--plot", "new", flag, -45, flag, -36, code=2)
        invalid = [
            (LOW, -240.001), (LOW, 0), (LOW, "-0"), (HIGH, .001), (HIGH, -90),
            (LOW, -240, HIGH, -240), (LOW, -60, HIGH, -61),
            ("--floor-db", -60, HIGH, -60), (HIGH, -70, "--floor-db", -60),
            ("--floor-db", 0, LOW, -70), ("--floor-db", -241, LOW, -70),
        ]
        invalid += [(flag, value) for flag in (LOW, HIGH)
                    for value in ("", "nan", "inf", "-inf", "1e999", "-35dB")]
        for flags in invalid:
            with self.subTest(flags=flags):
                self.invoke("--inspect", *flags, code=2)
                self.invoke("--png", target, "--features", "new", "--quiet", "--force", *flags, code=2)
        valid = (LOW, -100, HIGH, -15)
        self.invoke(*valid, "--png", target, "--peaks", "new", code=1)
        self.invoke(*valid, "--plot", self.source, "--png", target, "--force", code=1)
        self.invoke(*valid, "--band-plot", "same", "--audio", "./same", "--force", code=1)
        self.invoke(*valid, "--plot", "absent/new", "--png", target, "--force", code=1)
        self.invoke(*valid, "--png", target, "--quiet", "--force")
        self.assertTrue(target.read_bytes().startswith(b"\x89PNG\r\n\x1a\n"))


    def test_adjacent_absolute_limits_show_distinct_relative_offsets(self):
        import xml.etree.ElementTree as ET
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = BINARY.parent / "examples" / "calls.wav"
            plot, bands = root / "micro.svg", root / "micro-bands.svg"
            subprocess.run([BINARY, source, "--end-s", "0.2", "--display-floor-db",
                            "-90.00000000000001", "--ceiling-db", "-90",
                            "--plot", plot, "--band-plot", bands, "--quiet"], check=True)
            for path, x in [(plot, 1347), (bands, 109)]:
                tree = ET.parse(path)
                self.assertIn("relative to -90 dBFS", " ".join(tree.getroot().itertext()))
                values = [float(node.text) for node in tree.iter("{http://www.w3.org/2000/svg}text")
                          if float(node.get("x")) == x]
                self.assertEqual(len(values), 7)
                self.assertEqual(values[0], 0)
                self.assertTrue(all(a > b for a, b in zip(values, values[1:])))


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
