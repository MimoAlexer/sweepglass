"""CLI routing, timeline and publication of the two loudness exports."""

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


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
REPORT, HISTORY = "--loudness", "--loudness-history"
FIELDS = """version sample_rate_hz channel start_sample end_sample_exclusive samples
history_rows unused_tail_samples momentary_blocks short_term_blocks
absolute_gate_lufs absolute_blocks relative_gate_lufs effective_gate_lufs
integrated_blocks integrated_lufs max_momentary_lufs max_short_term_lufs""".split()
COLUMNS = "tick,end_sample_exclusive,end_s,momentary_lufs,short_term_lufs".split(",")
RATE, START, COUNT = 8001, 37, 24821
PEERS = ("png", "plot", "peaks", "tracks", "features", "spectrum", "psd", "pitch",
         "events", "labels", "stereo", "coherence", "channel-stats", "waveform",
         "envelope", "delay", "bands", "band-plot", "flux", "onsets", "onset-labels",
         "harmonics", "notes", "note-labels", "midi", "cues", "audio", "aligned-audio",
         "noise-profile", "band-audio", "residual-audio", "float-audio", "matrix", "complex-matrix", "npz",
         "compare", "compare-frames", "pair-audio", "difference-audio", "compare-summary",
         "error-ranges", "error-labels")


def recording(rate=RATE, count=COUNT, bad_tail=False):
    # Antiphase stereo gives exactly silent mix and mid, and side == FL.
    # A non-silent prefix before the selection must not leak into the mix.
    if bad_tail:
        fmt = struct.pack("<HHIIHH", 3, 2, rate, 8 * rate, 8, 32)
        data = struct.pack("<ff", .25, -.25) * (START + count - 1)
        data += struct.pack("<ff", .25, float("nan"))
    else:
        fmt = struct.pack("<HHIIHHHHI", 0xfffe, 2, rate, 4 * rate, 4, 16, 22, 16, 3)
        fmt += bytes.fromhex("01000000 0000 1000 8000 00aa00389b71")
        block = b"".join(struct.pack("<hh", v, -v) for v in (0, 8000, 12000, 8000, 0, -8000, -12000, -8000))
        data = struct.pack("<hh", 16000, 16000) * START + (block * (count // 8 + 1))[:4 * count]
    body = b"WAVEfmt " + struct.pack("<I", len(fmt)) + fmt + struct.pack("<4sI", b"data", len(data)) + data
    return b"RIFF" + struct.pack("<I", len(body)) + body


def expected(rate, count):
    n = count * 10 // rate
    momentary = max(0, n - 3)
    return dict(supported_rate=True, history_rows=n, unused_tail_samples=count - (n * rate + 9) // 10,
                momentary_blocks=momentary, short_term_blocks=max(0, n - 29),
                summary_fits_limits=momentary <= 8388608, summary_buffer_bytes=momentary * 8)


class LoudnessCliTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="private_measure_17 ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "recording_X45.wav"
        self.source.write_bytes(recording())
        self.report = self.root / "summary_B22.json"
        self.history = self.root / "time points.csv"
        self.crop = ("--start-sample", START)
        self.files = (REPORT, self.report, HISTORY, self.history)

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

    def read_report(self):
        text = self.report.read_text(encoding="utf-8")
        for path in (self.root, self.source, self.report, self.history):
            self.assertNotIn(path.name, text)
        report = json.loads(text)
        self.assertTrue(set(FIELDS).issubset(report))
        for key, value in report.items():
            if isinstance(value, float):
                self.assertTrue(math.isfinite(value), key)
        return report

    def read_history(self):
        with self.history.open(encoding="utf-8", newline="") as stream:
            reader = csv.DictReader(stream)
            self.assertEqual(reader.fieldnames, COLUMNS)
            return list(reader)

    def test_inspection_on_both_sides_of_tick_and_rate_boundaries(self):
        for rate, count in ((8000, 1), (8000, 799), (8000, 800), (8001, 800), (8001, 801),
                            (8001, 3200), (8001, 3201), (8001, 24002), (8001, 24003),
                            (384000, 38401), (7999, 3201), (384001, 3201)):
            with self.subTest(rate=rate, count=count):
                self.source.write_bytes(recording(rate, count))
                before = self.snapshot()
                data = json.loads(self.invoke(*self.crop, "--inspect"))
                self.assertEqual(self.snapshot(), before)
                info = data["loudness"]
                supported = 8000 <= rate <= 384000
                self.assertIs(info["supported_rate"], supported)
                self.assertIs(info["summary_fits_limits"], supported)
                if supported:
                    self.assertEqual(info, expected(rate, count))
                    self.invoke(*self.crop, *self.files, "--force", "--quiet")
                    self.assertEqual(len(self.read_history()), info["history_rows"])
                else:
                    for name in set(expected(rate, count)) - {"supported_rate", "summary_fits_limits"}:
                        self.assertIsNone(info[name])
                    for key in (REPORT, HISTORY):
                        self.invoke(*self.crop, key, self.report, "--force", "--features", "new", code=2)

    def test_two_standalone_outputs_and_absolute_rational_clock(self):
        args = (*self.crop, "--channel", "fl")
        self.assertIn(self.report.name.encode(), self.invoke(*args, REPORT, self.report))
        self.assertFalse(self.history.exists())
        self.invoke(*args, HISTORY, self.history, "--quiet")
        info = self.read_report()
        rows = self.read_history()
        plan = json.loads(self.invoke(*args, "--inspect"))
        self.assertEqual(info["version"], plan["version"])
        for key, value in dict(channel="FL", sample_rate_hz=RATE, samples=COUNT,
                               start_sample=START, end_sample_exclusive=START + COUNT).items():
            self.assertEqual(info[key], value, key)
        for key in ("history_rows", "unused_tail_samples", "momentary_blocks", "short_term_blocks"):
            self.assertEqual(info[key], expected(RATE, COUNT)[key], key)
        self.assertEqual(len(rows), 31)
        for tick, row in enumerate(rows, 1):
            end = START + (tick * RATE + 9) // 10
            self.assertEqual((int(row["tick"]), int(row["end_sample_exclusive"])), (tick, end))
            self.assertAlmostEqual(float(row["end_s"]), end / RATE, places=9)
            for name, first in (("momentary_lufs", 4), ("short_term_lufs", 30)):
                if tick < first:
                    self.assertEqual(row[name], "")
                else:
                    self.assertTrue(math.isfinite(float(row[name])))
        self.assertEqual(info["integrated_blocks"], len(rows) - 3)
        self.assertIsNotNone(info["integrated_lufs"])
        for name in ("momentary_lufs", "short_term_lufs"):
            peak = max(float(row[name]) for row in rows if row[name])
            self.assertAlmostEqual(peak, info["max_" + name], places=8)
        # None of the transform, frequency or display controls changes these outputs.
        baseline = self.report.read_bytes(), self.history.read_bytes()
        self.invoke(*args, *self.files, "--fft", 1024, "--window", 128, "--hop", 11,
                    "--min-hz", 0, "--max-hz", 0, "--floor-db", -10, "--force", "--quiet")
        self.assertEqual((self.report.read_bytes(), self.history.read_bytes()), baseline)

    def test_routing_and_silence_are_independent_of_unselected_prefix(self):
        args = (*self.crop, *self.files, "--quiet", "--force")
        for label in ("mix", "mid"):
            self.invoke(*args, "--channel", label)
            report = self.read_report()
            self.assertEqual(report["channel"], label)
            self.assertEqual((report["absolute_blocks"], report["integrated_blocks"]), (0, 0))
            for key in ("integrated_lufs", "max_momentary_lufs", "max_short_term_lufs"):
                self.assertIsNone(report[key])
            rows = self.read_history()
            self.assertEqual(len(rows), 31)
            self.assertTrue(all(r["momentary_lufs"] == r["short_term_lufs"] == "" for r in rows))
        results = []
        for label in ("FL", "1", "side", "FR"):
            self.invoke(*args, "--channel", label)
            report = self.read_report()
            self.assertEqual(report.pop("channel"), label)
            self.assertTrue(math.isfinite(report["integrated_lufs"]))
            results.append((report, self.history.read_bytes()))
        self.assertTrue(all(value == results[0] for value in results[1:]))

    def test_preserves_all_prior_exports_and_summary_on_exit_three(self):
        ref = self.root / "reference.wav"
        ref.write_bytes(recording())
        args = (*self.crop, "--end-sample", START + 3419, "--channel", "fl", "--summary",
                "--max-width", 5, "--max-height", 8, "--columns", 12, "--noise-range", "0:256",
                "--fft", 256, "--hop", 128, "--fundamental-hz", 250, "--reference", ref,
                "--check-error", .125, "--error-gap", 3, "--embed-cues", "error-peaks", "--mark-errors")
        first, before = self.export(PEERS, *args, code=3)
        extra = ("loudness", "loudness-history")
        second, after = self.export((*PEERS, *extra), *args, code=3)
        self.assertEqual(first, second)
        for name, data in before.items():
            self.assertEqual(after[name], data, name)
        self.assertEqual(json.loads(after["loudness"])["momentary_blocks"], 1)
        self.assertEqual(len(after["loudness-history"].splitlines()), 5)

    def test_cli_failures_preserve_files(self):
        help_text = subprocess.check_output([BINARY, "--help"], text=True, timeout=10)
        self.report.write_bytes(b"old report")
        self.history.write_bytes(b"old history")
        for option, output in ((REPORT, self.report), (HISTORY, self.history)):
            self.assertIn(option, help_text)
            for args in ((), ("",), (output, option, "again"), (output, "--inspect")):
                self.invoke(option, *args, code=2)
            self.invoke(option, output, "--summary", "--peaks", "new", code=1)
            self.invoke(option, self.source, "--force", code=1)
            self.invoke(option, output, "--features", "./" + output.name, "--force", code=1)
        self.invoke(REPORT, "same", HISTORY, "./same", "--force", code=1)
        self.invoke(REPORT, self.report, HISTORY, "missing/file", "--force", "--summary", code=1)
        try:
            os.link(self.source, self.root / "source-alias")
        except (OSError, NotImplementedError) as error:
            self.skipTest(f"hard links unavailable: {error}")
        self.invoke(REPORT, self.report, HISTORY, "source-alias", "--force", code=1)

    def test_invalid_float_after_last_tick_and_complete_fft_cancels_all_outputs(self):
        self.source.write_bytes(recording(count=3259, bad_tail=True))
        args = (*self.crop, "--allow-float", "--channel", 1, "--fft", 256, "--hop", 128)
        plan = json.loads(self.invoke(*args, "--inspect"))
        self.assertEqual(plan["loudness"]["unused_tail_samples"], 58)
        self.assertEqual(plan["stft"]["ignored_tail_samples"], 59)
        self.invoke(*args, "--features", "frames", "--quiet")
        self.report.write_bytes(b"previous")
        self.history.write_bytes(b"previous")
        for flags in ((REPORT, self.report), (HISTORY, self.history),
                      (*self.files, "--features", "frames", "--summary", "--png", "new")):
            problem = self.invoke(*args, *flags, "--force", code=1)
            self.assertIn(f"sample {START + 3258}", problem)
            self.assertIn("channel 2", problem)
        self.invoke(*args, "--end-sample", START + 3258, *self.files, "--force", "--quiet")
        self.assertEqual(len(self.read_history()), 4)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
