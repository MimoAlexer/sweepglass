"""CLI behavior and output isolation for selected-band event exports."""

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
HEADER = ("event_id,first_frame,last_frame,active_frames,start_sample,end_sample_exclusive,"
          "start_s,end_s,duration_s,mean_band_power,peak_frame,peak_band_dbfs,peak_bin,peak_hz")
OTHER = ("png", "plot", "peaks", "tracks", "features", "spectrum", "pitch", "stereo")
DEFAULTS = ("--event-db", "-50", "--event-gap", "0", "--event-min", "1")


class EventCliTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="sweepglass event CLI ")
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.source = self.root / "field recording.wav"
        self.target = self.root / "detected events.csv"
        self.write((0, 128, 0, 16000, 16000, 8192, 0, 4096, 0))

    def write(self, levels, bits=16):
        # Each level supplies one 64-sample stereo block. The left channel has
        # an exactly representable quarter-rate tone even at one PCM32 count.
        pair = struct.Struct("<hh" if bits == 16 else "<ii")
        with wave.open(str(self.source), "wb") as stream:
            stream.setnchannels(2)
            stream.setsampwidth(bits // 8)
            stream.setframerate(8000)
            for level in levels:
                left = (0, level, 0, -level) * 2
                right = (0, 0, level // 2, 0, 0, 0, -(level // 2), 0)
                stream.writeframes(b"".join(pair.pack(a, b) for a, b in zip(left, right)) * 8)

    def snapshot(self):
        return {p.name: (p.lstat().st_ino, p.lstat().st_mode,
                         os.readlink(p) if p.is_symlink() else p.read_bytes())
                for p in self.root.iterdir()}

    def invoke(self, *args, code=0):
        cmd = [BINARY, self.source.name, "--fft", 64, "--hop", 64, *args]
        before = self.snapshot() if code else None
        result = subprocess.run(list(map(str, cmd)), cwd=self.root, text=True,
                                capture_output=True, timeout=12)
        self.assertEqual(result.returncode, code, f"{cmd!r}\n{result.stderr}")
        if code or "--quiet" in args:
            self.assertEqual(result.stdout, "")
        if code:
            self.assertEqual(self.snapshot(), before)
            self.assertIn("sweepglass:", result.stderr)
            self.assertNotIn(".sweepglass-", result.stderr)
            return result.stderr
        self.assertEqual(result.stderr, "")
        return result.stdout

    def rows(self):
        with self.target.open(newline="", encoding="ascii") as stream:
            csv_file = csv.DictReader(stream)
            self.assertEqual(csv_file.fieldnames, HEADER.split(","))
            rows = list(csv_file)
        self.assertTrue(all(None not in row and None not in row.values() for row in rows))
        return rows

    def export(self, *args):
        self.invoke("--events", self.target, "--force", "--quiet", *args)
        return self.rows()

    def test_help_standalone_default_summary_and_quiet(self):
        help_text = subprocess.check_output([BINARY, "--help"], text=True, timeout=10)
        for option in ("--events", "--event-db", "--event-gap", "--event-min"):
            self.assertIn(option, help_text)
        summary = self.invoke("--events", self.target.name)
        baseline = self.rows()
        self.assertTrue(baseline)
        self.assertIn(self.target.name, summary)
        self.assertIn(f"{len(baseline)} event", summary)
        self.assertEqual(self.export(*DEFAULTS), baseline)
        self.write((0,))
        summary = self.invoke("--force", "--events", self.target.name)
        self.assertIn("0 event", summary)
        self.assertEqual(self.rows(), [])

    def test_limits_and_invalid_values(self):
        self.assertTrue(self.export("--event-db", "-240", "--event-gap", 0, "--event-min", 1))
        self.assertEqual(self.export("--event-db", 0, "--event-gap", 65535,
                                     "--event-min", 4294967295), [])
        for flag, values in (
            ("--event-db", ("-240.00001", "1e-12", "nan", "-inf", "0x1", "-50dB")),
            ("--event-gap", ("-1", "65536", "0.5", "1e3", 1 << 64)),
            ("--event-min", ("0", "-1", "4294967296", "1.5", "1e2", 1 << 64)),
        ):
            for value in values:
                with self.subTest(option=flag, invalid=value):
                    self.invoke("--events", self.target, "--force", flag, value, code=2)

    def test_event_controls_require_an_event_output_even_at_defaults(self):
        for flag, value in zip(DEFAULTS[::2], DEFAULTS[1::2]):
            with self.subTest(option=flag):
                self.invoke("--features", "other", flag, value, code=2)
                self.invoke("--inspect", flag, value, code=2)
                self.invoke("--events", self.target, flag, code=2)
                self.invoke("--events", self.target, flag, value, flag, value, code=2)
        for flags in (("--events",), ("--events", ""), ("--events", "--quiet"),
                      ("--events", "a", "--events", "b"), ("--inspect", "--events", "a"),
                      ("--events", "a", "--inspect"), ("--events", "a", "--refine"),
                      ("--events", "a", "--track-gap", 1), ("--events", "a", "--pitch-low", 300),
                      ("--events", "a", "--overlay-tracks", 2)):
            with self.subTest(options=flags):
                self.invoke(*flags, code=2)

    def test_inspect_conservative_bound_for_any_signal(self):
        before = self.snapshot()
        for end, frames in ((1, 1), (128, 2), (192, 3), (512, 8), (576, 9)):
            with self.subTest(frames=frames):
                plan = json.loads(self.invoke("--inspect", "--end-sample", end,
                                              "--min-hz", 2000, "--max-hz", 2000))
                self.assertEqual(plan["stft"]["frames"], frames)
                self.assertEqual(plan["csv"]["event_rows_upper_bound"], (frames + 1) // 2)
        self.assertEqual(self.snapshot(), before)

    def test_reuse_exported_db_value_as_an_inclusive_threshold(self):
        for level in (1, 137, (1 << 30) - 17, (1 << 31) - 1):
            self.write((level,), bits=32)
            for band in ((), ("--min-hz", 2000, "--max-hz", 2000)):
                with self.subTest(pcm32=level, band=band):
                    args = ("--channel", 1, "--floor-db", -1, "--top", 1, *band)
                    event = self.export(*args, "--event-db", -240)
                    self.assertEqual(len(event), 1)
                    exact = event[0]["peak_band_dbfs"]
                    db = float(exact)
                    self.assertTrue(-240 < db < 0)
                    # Reusing a reported dB value must not lose the peak through
                    # inverse-log rounding. Exercise its immediate neighbors too.
                    self.assertEqual(self.export(*args, "--event-db", exact), event)
                    self.assertEqual(self.export(*args, "--event-db",
                                                 repr(math.nextafter(db, -math.inf))), event)
                    self.assertEqual(self.export(*args, "--event-db",
                                                 repr(math.nextafter(db, math.inf))), [])

    def test_refuse_overwrites_and_aliases_before_other_publication(self):
        self.target.write_bytes(b"existing export")
        error = self.invoke("--events", self.target, "--png", "new.png", "--quiet", code=1)
        self.assertIn(self.target.name, error)
        self.assertIn("--force", error)
        self.invoke("--events", self.source, "--force", "--features", "new.csv", code=1)
        for name in OTHER:
            with self.subTest(output=name):
                self.invoke("--events", "same", "--" + name, "./same", "--force", code=1)
        source_bytes = self.source.read_bytes()
        self.assertTrue(self.export())
        self.assertEqual(self.source.read_bytes(), source_bytes)

    def test_hardlink_alias_to_input_and_another_export(self):
        try:
            os.link(self.source, self.target)
        except (OSError, NotImplementedError) as error:
            self.skipTest(f"hard links unavailable: {error}")
        self.invoke("--force", "--events", self.target, "--png", "new.png", code=1)
        self.target.unlink()
        prior = self.root / "prior.csv"
        prior.write_bytes(b"previous results")
        os.link(prior, self.target)
        self.invoke("--force", "--events", self.target, "--features", prior, code=1)

    def test_preserve_dangling_and_existing_symlinks(self):
        for name in (self.source.name, "missing.csv"):
            with self.subTest(target=name):
                try:
                    self.target.symlink_to(name)
                except (OSError, NotImplementedError) as error:
                    self.skipTest(f"symbolic links unavailable: {error}")
                self.invoke("--force", "--events", self.target, "--peaks", "new.csv", code=1)
                self.target.unlink()

    def test_quiet_keeps_diagnostics_and_preserves_prior_results(self):
        self.target.write_bytes(b"prior event export")
        bad_path = "absent/other events.csv"
        error = self.invoke("--quiet", "--force", "--features", self.target,
                            "--events", bad_path, code=1)
        self.assertIn(bad_path, error)
        self.source.write_bytes(b"invalid audio")
        error = self.invoke("--quiet", "--force", "--events", self.target,
                            "--features", "new.csv", code=1)
        self.assertIn("WAV", error)

    def test_combined_outputs_are_byte_identical(self):
        region = ("--channel", "side", "--start-sample", 3, "--end-sample", 555,
                  "--min-hz", 500, "--max-hz", 3200)
        controls = ("--event-db", -45, "--event-min", 1, "--event-gap", 1)
        self.assertTrue(self.export(*region, *controls))
        expected = self.target.read_bytes()
        self.target.unlink()
        others = {name: self.root / ("other." + name) for name in OTHER}
        outputs = [item for name, path in others.items() for item in ("--" + name, path)]
        args = (*region, *outputs, "--refine", "--overlay-tracks", 2, "--track-gap", 2,
                "--log-frequency", "--max-width", 5, "--max-height", 9,
                "--top", 2, "--floor-db", -75, "--quiet")
        self.invoke(*args)
        baseline = {name: path.read_bytes() for name, path in others.items()}
        for path in others.values():
            path.unlink()
        self.invoke("--events", self.target, *args, *controls)
        self.assertEqual(self.target.read_bytes(), expected)
        for name, path in others.items():
            self.assertEqual(path.read_bytes(), baseline[name], name)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
