"""Known-fundamental CSV planning and integration through the real CLI."""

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
HEADER = ("frame,start_sample,time_s,valid_samples,fundamental_hz,harmonic,frequency_hz,"
          "amplitude,dbfs,relative_db,dc_offset,residual_rms,thd,thd_db").split(",")
RATE, WINDOW, HOP = 8192, 128, 43
START, END, FREQ = 13, 796, 384.5
GRID = ("--window", WINDOW, "--hop", HOP, "--fft", 512)
CROP = ("--start-sample", START, "--end-sample", END)
FUND, COUNT = "--fundamental-hz", "--harmonic-count"
PEERS = ("png", "plot", "peaks", "tracks", "features", "spectrum", "psd", "pitch",
         "events", "labels", "stereo", "coherence", "channel-stats", "audio", "band-audio",
         "waveform", "envelope", "delay", "aligned-audio", "bands", "band-plot", "flux",
         "onsets", "onset-labels")


class HarmonicsCliTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="sweepglass harmonics ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "test signal.wav"
        self.table = self.root / "harmonic fits.csv"
        pcm = bytearray()
        for i in range(960):
            t = math.tau * FREQ * i / RATE
            left = 725 + 13000 * math.sin(t) + 1800 * math.cos(2 * t) + 650 * math.sin(5 * t)
            right = 2500 * math.cos(3 * t) - 250
            pcm.extend(struct.pack("<hh", round(left), round(right)))
        with wave.open(str(self.source), "wb") as wav:
            wav.setnchannels(2)
            wav.setsampwidth(2)
            wav.setframerate(RATE)
            wav.writeframes(pcm)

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

    def rows(self, data):
        reader = csv.DictReader(io.StringIO(data.decode("ascii")))
        self.assertEqual(reader.fieldnames, HEADER)
        rows = list(reader)
        self.assertTrue(all(None not in row and None not in row.values() for row in rows))
        return rows

    def check_layout(self, data, start, stop, count, frequency):
        rows = self.rows(data)
        frames = 1 + max(0, stop - start - WINDOW) // HOP
        valid = min(WINDOW, stop - start)
        self.assertEqual(len(rows), count * frames)
        for index, row in enumerate(rows):
            frame, offset = divmod(index, count)
            first = start + frame * HOP
            self.assertEqual([int(row[k]) for k in ("frame", "start_sample", "valid_samples", "harmonic")],
                             [frame, first, valid, offset + 1])
            self.assertAlmostEqual(float(row["time_s"]), (first + WINDOW / 2) / RATE, delta=1e-12)
            self.assertEqual(float(row["fundamental_hz"]), frequency)
            self.assertEqual(float(row["frequency_hz"]), frequency * (offset + 1))
            if valid < WINDOW:
                self.assertEqual([row[k] for k in HEADER[7:]], [""] * 7)
            else:
                self.assertNotEqual(row["amplitude"], "")

    def test_default_count_and_exact_frame_order(self):
        text = subprocess.check_output([BINARY, "--help"], text=True, timeout=10)
        for flag in ("--harmonics", FUND, COUNT):
            self.assertIn(flag, text)
        common = (*CROP, *GRID, "--channel", 1)
        for options in ((), (COUNT, 16)):
            plan = json.loads(self.invoke("--inspect", *common, *options))
            self.assertIsNone(plan["csv"]["harmonic_rows"])
        plan = json.loads(self.invoke(*common, "--inspect", FUND, FREQ))
        expected = (1 + (END - START - WINDOW) // HOP) * 5
        self.assertEqual(plan["csv"]["harmonic_rows"], expected)
        self.assertGreater(plan["stft"]["ignored_tail_samples"], 0)
        summary = self.invoke(*common, "--harmonics", self.table, FUND, FREQ)
        self.assertIn(f"{expected} harmonic rows", summary)
        self.assertIn(self.table.name, summary)
        self.assertEqual(set(self.root.iterdir()), {self.source, self.table})
        data = self.table.read_bytes()
        self.check_layout(data, START, END, 5, FREQ)
        explicit = self.export(("harmonics",), COUNT, 5, FUND, FREQ, *common)
        self.assertEqual(explicit["harmonics"], data)

    def test_guard_frequencies_use_window_not_padded_fft_or_bin_crop(self):
        # At 8192 Hz the minimum is 128 Hz and the highest modeled harmonic
        # can reach 4032 Hz. A 512-point padded transform has a finer grid.
        for count, frequency in ((2, 128), (2, 2016), (16, 252), (5, FREQ)):
            with self.subTest(count=count, frequency=frequency):
                options = (*CROP, COUNT, count, FUND, frequency)
                native = self.export(("harmonics",), *options, "--fft", WINDOW, "--hop", HOP)
                self.check_layout(native["harmonics"], START, END, count, frequency)
                cropped = (*options, *GRID, "--min-hz", 3072, "--max-hz", 3072)
                plan = json.loads(self.invoke("--inspect", *cropped))
                self.assertEqual(plan["csv"]["harmonic_rows"], count * plan["stft"]["frames"])
                self.assertEqual(self.export(("harmonics",), *cropped), native)

    def test_short_selection_keeps_metadata_and_blanks_all_fit_fields(self):
        for length in (1, 17, WINDOW - 1, WINDOW):
            with self.subTest(length=length):
                end = START + length
                options = (*GRID, "--start-sample", START, "--end-sample", end, COUNT, 7, FUND, FREQ)
                plan = json.loads(self.invoke("--inspect", *options))
                self.assertEqual(plan["csv"]["harmonic_rows"], 7)
                self.assertEqual(plan["stft"]["padded_samples"], WINDOW - length)
                data = self.export(("harmonics",), *options)["harmonics"]
                self.check_layout(data, START, end, 7, FREQ)

    def test_harmonics_and_prior_exports_are_independent(self):
        common = (*CROP, *GRID, "--channel", "side", "--pair", "2,1",
                  "--min-hz", 256, "--max-hz", 1536)
        controls = ("--overlay-tracks", 2, "--refine", "--phase", "--prominence-db", 3,
                    "--peak-spacing-hz", 130, "--log-frequency", "--max-height", 8,
                    "--event-db", -46, "--mark-events", "--bands-per-octave", 6,
                    "--onset-db", -60, "--mark-onsets", "--lag-samples", 3)
        flags = (FUND, FREQ, COUNT, 7)
        baseline = self.export(PEERS, *common, *controls)
        baseline.update(self.export(("harmonics",), *common, *flags))
        combined = self.export((*PEERS, "harmonics"), *common, *controls, *flags)
        for name, data in baseline.items():
            self.assertEqual(combined[name], data, name)

    def test_invalid_controls_and_guard_violations_leave_prior_outputs_alone(self):
        self.table.write_bytes(b"previous run")
        for args in (("--harmonics",), ("--harmonics", ""), ("--harmonics", "a"),
                     ("--harmonics", "a", COUNT, 3), ("--inspect", "--harmonics", "a", FUND, 256),
                     ("--harmonics", "a", FUND, 256, "--harmonics", "b"),
                     ("--harmonics", "a", FUND), ("--inspect", COUNT), ("--inspect", COUNT, 2, COUNT, 3),
                     ("--inspect", FUND, 256, FUND, 256), ("--pitch", "a", FUND, 128),
                     ("--spectrum", "a", COUNT, 2), ("--bands", "a", FUND, 128, COUNT, 2)):
            with self.subTest(args=args):
                self.invoke(*GRID, *args, code=2)
        for count, hz in ((1, 256), (17, 128), ("3.5", 128), (1 << 64, 128),
                          (2, 127.99), (2, 2016.01), (16, 252.01), (5, 807),
                          (2, 0), (2, -128), (2, "nan"), (2, "inf"), (2, "256Hz")):
            with self.subTest(count=count, frequency=hz):
                args = (*GRID, COUNT, count, FUND, hz)
                self.invoke("--inspect", *args, code=2)
                self.invoke(*args, "--force", "--quiet", "--harmonics", self.table,
                            "--features", "new.csv", code=2)
        self.invoke(*GRID, "--inspect", COUNT, 17, code=2)
        self.invoke(*GRID, "--inspect", FUND, 807, code=2)

    def test_existing_and_shared_destinations_are_protected(self):
        self.table.write_bytes(b"previous run")
        flags = (*GRID, FUND, FREQ, "--quiet")
        self.invoke(*flags, "--harmonics", self.table, "--pitch", "new.csv", code=1)
        self.invoke(*flags, "--force", "--harmonics", self.source, "--psd", self.table, code=1)
        self.invoke(*flags, "--force", "--harmonics", "absent/new", "--bands", self.table, code=1)
        for name in PEERS:
            with self.subTest(output=name):
                self.invoke(*flags, "--force", "--harmonics", "same", "--" + name, "./same", code=1)
        original = self.source.read_bytes()
        self.invoke(*flags, "--force", "--harmonics", self.table)
        self.check_layout(self.table.read_bytes(), 0, 960, 5, FREQ)
        self.assertEqual(self.source.read_bytes(), original)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
