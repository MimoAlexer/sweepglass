"""Black-box PSD planning, destination safety and simultaneous output checks."""

import csv
import json
import math
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
import wave


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
OTHER = ("png", "plot", "peaks", "tracks", "features", "spectrum", "pitch", "stereo", "events")


class PsdCliTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="sweepglass PSD ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / "field test.wav"
        self.target = self.root / "averaged power.csv"
        with wave.open(str(self.source), "wb") as audio:
            audio.setnchannels(2)
            audio.setframerate(8192)
            audio.setsampwidth(2)
            samples = bytearray()
            for i in range(896):
                left = round(15360 * math.sin(math.tau * i / 16)) if i < 640 else 0
                right = round(8192 * math.cos(math.tau * i / 8)) if i >= 128 else 0
                samples += struct.pack("<hh", left, right)
            audio.writeframes(samples)

    def snapshot(self):
        return {p.name: (p.lstat().st_ino, p.lstat().st_mode,
                         os.readlink(p) if p.is_symlink() else p.read_bytes())
                for p in self.root.iterdir()}

    def invoke(self, *options, code=0):
        before = self.snapshot() if code else None
        command = [BINARY, self.source.name, "--fft", 128, "--hop", 32, *options]
        p = subprocess.run(list(map(str, command)), cwd=self.root, capture_output=True,
                           text=True, timeout=10)
        self.assertEqual(p.returncode, code, f"{command!r}\n{p.stderr}")
        if code or "--quiet" in options:
            self.assertEqual(p.stdout, "")
        if code:
            self.assertEqual(self.snapshot(), before)
            self.assertIn("sweepglass:", p.stderr)
            self.assertNotIn(".sweepglass-", p.stderr)
            return p.stderr
        self.assertEqual(p.stderr, "")
        return p.stdout

    def test_standalone_summary_and_plan_rows(self):
        self.assertIn("--psd", subprocess.check_output([BINARY, "--help"], text=True, timeout=10))
        for bounds, bins in (((), range(65)),
                             (("--start-sample", 37, "--min-hz", 257, "--max-hz", 1280), range(5, 21)),
                             (("--end-sample", 1, "--min-hz", 512, "--max-hz", 512), [8])):
            with self.subTest(bounds=bounds):
                plan = json.loads(self.invoke("--inspect", *bounds))
                self.assertEqual(plan["csv"]["psd_rows"], len(bins))
                self.assertEqual(plan["csv"]["spectrum_rows"], len(bins) * plan["stft"]["frames"])
                summary = self.invoke("--psd", self.target.name, *bounds)
                self.assertIn(self.target.name, summary)
                self.assertIn("psd", summary.lower())
                with self.target.open(newline="", encoding="ascii") as stream:
                    rows = list(csv.DictReader(stream))
                self.assertEqual([int(row["bin"]) for row in rows], list(bins))
                self.assertEqual({int(row["frames"]) for row in rows}, {plan["stft"]["frames"]})
                self.target.unlink()

    def test_usage_errors_preserve_prior_file(self):
        self.target.write_bytes(b"earlier table")
        for opts in (("--psd",), ("--psd", ""), ("--psd", "--quiet"),
                     ("--psd", self.target, "--psd", "duplicate"),
                     ("--inspect", "--psd", self.target), ("--psd", self.target, "--inspect")):
            with self.subTest(options=opts):
                self.invoke(*opts, code=2)
        for opts in (("--log-frequency",), ("--max-height", 3), ("--refine",),
                     ("--event-db", -40), ("--pitch-low", 512), ("--track-gap", 2)):
            with self.subTest(options=opts):
                self.invoke("--psd", self.target, "--force", *opts, code=2)

    def test_destination_conflicts_precede_any_other_output(self):
        self.target.write_bytes(b"prior result")
        err = self.invoke("--quiet", "--png", "new.png", "--psd", self.target, code=1)
        self.assertIn(self.target.name, err)
        self.invoke("--force", "--png", "new.png", "--psd", self.source, code=1)
        self.invoke("--force", "--peaks", self.target, "--psd", "missing/psd.csv", code=1)
        for flag in OTHER:
            with self.subTest(flag=flag):
                self.invoke("--force", "--psd", "same", "--" + flag, "./same", code=1)
        original = self.source.read_bytes()
        self.invoke("--force", "--psd", self.target, "--quiet")
        self.assertTrue(self.target.read_bytes().startswith(b"bin,frequency_hz,"))
        self.assertEqual(self.source.read_bytes(), original)

    def test_aliases_cannot_replace_another_table_or_audio(self):
        prior = self.root / "events.csv"
        prior.write_bytes(b"events")
        for kind, source in (("hard", prior), ("hard", self.source),
                             ("symbolic", self.source), ("symbolic", self.root / "absent")):
            with self.subTest(kind=kind, source=source.name):
                try:
                    if kind == "hard":
                        os.link(source, self.target)
                    else:
                        self.target.symlink_to(source.name)
                except (OSError, NotImplementedError) as error:
                    self.skipTest(f"{kind} links unavailable: {error}")
                self.invoke("--force", "--events", prior, "--psd", self.target, code=1)
                self.target.unlink()

    def test_all_formats_match_separate_exports_even_with_display_pooling(self):
        selection = ("--start-sample", 37, "--end-sample", 842, "--channel", "side",
                     "--max-hz", 3840, "--quiet")
        # The log image omits DC. The PSD retains it at full bin resolution.
        self.invoke(*selection, "--psd", self.target)
        psd = self.target.read_bytes()
        self.assertEqual(len(psd.splitlines()), 1 + 61)
        self.target.unlink()

        paths = {flag: self.root / ("out." + flag) for flag in OTHER}
        outputs = [item for flag, path in paths.items() for item in ("--" + flag, path)]
        grouped = (*selection, *outputs, "--log-frequency", "--max-width", 6, "--max-height", 10,
                   "--overlay-tracks", 2, "--track-gap", 1, "--refine", "--floor-db", -58,
                   "--top", 3, "--event-db", -28, "--event-gap", 1, "--pitch-low", 160,
                   "--pitch-high", 1800)
        self.invoke(*grouped)
        expected = {flag: path.read_bytes() for flag, path in paths.items()}
        for path in paths.values():
            path.unlink()
        self.invoke("--psd", self.target, *grouped)
        self.assertEqual(self.target.read_bytes(), psd)
        for flag, path in paths.items():
            self.assertEqual(path.read_bytes(), expected[flag], flag)
        self.assertEqual(set(self.root.iterdir()), {self.source, self.target, *paths.values()})


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
