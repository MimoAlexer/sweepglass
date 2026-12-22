"""Range reporting is opt-in and follows the selected loudness signal."""

import csv
import json
import math
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
FLAG = "--loudness-range"
REPORT = "--loudness"
FIELDS = ("windows", "absolute_windows", "gated_windows", "relative_gate_lufs",
          "effective_gate_lufs", "low_lufs", "high_lufs", "range_lu")
RATE, START = 8003, 29
COUNT = 5 * RATE + 17
PEERS = ("png", "plot", "peaks", "tracks", "features", "spectrum", "psd", "pitch",
         "events", "labels", "stereo", "coherence", "channel-stats", "waveform",
         "envelope", "delay", "bands", "band-plot", "flux", "onsets", "onset-labels",
         "harmonics", "notes", "note-labels", "midi", "cues", "audio", "aligned-audio",
         "noise-profile", "band-audio", "residual-audio", "float-audio", "matrix", "complex-matrix", "npz",
         "compare", "compare-frames", "pair-audio", "difference-audio", "compare-summary",
         "error-ranges", "error-labels", "loudness-history")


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


class LoudnessRangeCliTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="private_range_A32 ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "session_L51.wav"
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

    def plan(self, *args):
        before = self.snapshot()
        result = json.loads(self.invoke(*self.crop, "--inspect", *args))
        self.assertEqual(self.snapshot(), before)
        return result

    def report(self, *args):
        _, output = self.export(("loudness",), *self.crop, *args, FLAG, "--quiet")
        raw = output["loudness"]
        for name in (self.source.name, self.root.name):
            self.assertNotIn(name.encode(), raw)
        value = json.loads(raw)["loudness_range"]
        self.assertEqual(set(value), set(FIELDS))
        return value

    def test_cropped_whole_seconds_and_inspection_are_opt_in(self):
        for seconds, adjustment in ((0, 1), (3, -1), (3, 0), (4, -1), (4, 0), (5, 17)):
            n = seconds * RATE + adjustment
            with self.subTest(samples=n):
                options = ("--end-sample", START + n, "--channel", 1)
                plain = self.plan(*options)
                extra = self.plan(*options, FLAG)
                loudness = extra["loudness"]
                count = max(0, n // RATE - 2)
                self.assertEqual(loudness.pop("range_windows"), count)
                self.assertEqual(loudness.pop("range_buffer_bytes"), 8 * count)
                self.assertEqual(extra, plain)
                measured = self.report(*options)
                self.assertEqual(measured["windows"], count)
                self.assertEqual(measured["absolute_windows"], count)
                self.assertEqual(measured["gated_windows"], count)
                if not count:
                    self.assertTrue(all(measured[key] is None for key in FIELDS[3:]))
                if count == 1:
                    self.assertEqual(measured["range_lu"], 0)
                    self.assertEqual(measured["low_lufs"], measured["high_lufs"])
                    self.assertTrue(math.isfinite(measured["high_lufs"]))
                if count >= 2:
                    self.assertGreater(measured["range_lu"], 0)
        self.source.write_bytes(recording(rate=7999))
        plan = self.plan(FLAG)["loudness"]
        self.assertIs(plan["supported_rate"], False)
        self.assertIsNone(plan["range_windows"])
        self.assertIsNone(plan["range_buffer_bytes"])
        self.invoke(FLAG, REPORT, "unsupported", code=2)

    def test_canceling_mix_and_pair_or_program_select_the_same_windows(self):
        silent = self.report()
        self.assertEqual(silent["windows"], 3)
        self.assertEqual((silent["absolute_windows"], silent["gated_windows"]), (0, 0))
        self.assertTrue(all(silent[key] is None for key in FIELDS[3:]))
        results = []
        for mode in ("pair", "program"):
            opts = ("--loudness-mode", mode, "--channel", "mid")
            plan = self.plan(FLAG, *opts)["loudness"]
            self.assertEqual(plan["channel"], mode)
            self.assertEqual(plan["range_windows"], 3)
            result = self.report(*opts)
            self.assertEqual(result["gated_windows"], 3)
            self.assertGreater(result["range_lu"], 0)
            results.append(result)
        self.assertEqual(results[0], results[1])
        # With a single full window, its level must match the final short-term tick.
        _, files = self.export(("loudness", "loudness-history"), *self.crop, "--end-sample",
                               START + 3 * RATE, "--channel", 1, FLAG, "--quiet")
        rows = list(csv.DictReader(files["loudness-history"].decode().splitlines()))
        self.assertEqual(len(rows), 30)
        single = json.loads(files["loudness"])["loudness_range"]
        self.assertAlmostEqual(single["low_lufs"], float(rows[-1]["short_term_lufs"]), places=8)

    def test_report_only_addition_keeps_prior_files_and_comparison_status(self):
        reference = self.root / "other.wav"
        reference.write_bytes(recording())
        args = (*self.crop, "--channel", "side", "--summary", "--loudness-mode", "pair",
                "--fft", 1024, "--hop", 512, "--min-hz", 875, "--max-hz", 1125,
                "--noise-range", "29:4096", "--fundamental-hz", 250, "--columns", 12,
                "--max-width", 6, "--max-height", 9, "--reference", reference,
                "--check-error", .01, "--error-gap", 2, "--embed-cues", "errors", "--mark-errors")
        names = (*PEERS, "loudness")
        first, plain = self.export(names, *args, code=3)
        second, augmented = self.export(names, *args, FLAG, code=3)
        self.assertEqual(second, first)
        for name in PEERS:
            self.assertEqual(augmented[name], plain[name], name)
        current = json.loads(augmented["loudness"])
        self.assertEqual(current.pop("loudness_range"), self.report("--loudness-mode", "pair"))
        self.assertEqual(current, json.loads(plain["loudness"]))

    def test_missing_report_conflicts_aliases_and_preexisting_files(self):
        self.assertIn(FLAG, subprocess.check_output([BINARY, "--help"], text=True, timeout=10))
        path = self.root / "existing.json"
        path.write_bytes(b"keep existing")
        for args in ((), ("--summary",), ("--loudness-history", "history"),
                     ("--features", path, "--force"), (FLAG, "--inspect"),
                     (REPORT, path, FLAG, "--force"), (REPORT, path, "--inspect")):
            self.invoke(FLAG, *args, code=2)
        self.invoke(FLAG, REPORT, path, "--summary", "--png", "new", code=1)
        self.invoke(FLAG, REPORT, self.source, "--force", code=1)
        self.invoke(FLAG, REPORT, path, "--loudness-history", "./existing.json", "--force", code=1)
        self.invoke(FLAG, REPORT, path, "--peaks", "missing/output", "--force", "--summary", code=1)
        self.invoke(FLAG, REPORT, path, "--channel", 1, "--quiet", "--force")
        self.assertEqual(json.loads(path.read_bytes())["loudness_range"]["windows"], 3)

    def test_invalid_float_after_final_second_blocks_entire_run(self):
        self.source.write_bytes(recording(broken=True))
        args = (*self.crop, "--allow-float", "--fft", 1024, "--hop", 512, "--channel", 1)
        self.invoke(*args, "--features", "frames", "--quiet")
        old = self.root / "old"
        old.write_bytes(b"previous report")
        for extra in ((), ("--summary", "--features", "frames", "--loudness-history", "history")):
            msg = self.invoke(*args, FLAG, REPORT, old, "--force", *extra, code=1)
            self.assertIn(f"sample {START + COUNT - 1}", msg)
            self.assertIn("channel 2", msg)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
