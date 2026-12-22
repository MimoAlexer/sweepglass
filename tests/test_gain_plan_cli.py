"""Opt-in gain planning through the CLI, including comparison and audio peers."""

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
TARGET, CEILING = "--target-lufs", "--ceiling-dbtp"
FIELDS = ("target_lufs", "ceiling_dbtp", "input_peak_dbtp", "requested_gain_db",
          "peak_limit_db", "gain_db", "gain_linear", "estimated_lufs", "estimated_peak_dbtp",
          "peak_limited")
RATE, START, COUNT = 8003, 17, 24026
PEERS = ("png", "plot", "peaks", "tracks", "features", "spectrum", "psd", "pitch",
         "events", "labels", "stereo", "coherence", "channel-stats", "waveform",
         "envelope", "delay", "bands", "band-plot", "flux", "onsets", "onset-labels",
         "harmonics", "notes", "note-labels", "midi", "cues", "audio", "aligned-audio",
         "noise-profile", "band-audio", "residual-audio", "float-audio", "matrix", "complex-matrix", "npz",
         "compare", "compare-frames", "pair-audio", "difference-audio", "compare-summary",
         "error-ranges", "error-labels", "loudness", "loudness-history", "loudness-plot", "true-peaks")


def recording(lfe_only=False, bad_tail=False):
    # The loudest stored channel is LFE. FL and FR have opposite polarity
    # and a 2:1 amplitude ratio, so their mid signal is one quarter of FL.
    width = 4 if bad_tail else 2
    stride = 6 * width
    fmt = struct.pack("<HHIIHHHHII", 0xfffe, 6, RATE, RATE * stride, stride, 8 * width,
                      22, 8 * width, 0x60f, 3 if bad_tail else 1)
    fmt += bytes.fromhex("0000 1000 8000 00aa00389b71")
    pack = struct.Struct("<6f" if bad_tail else "<6h").pack
    block = bytearray()
    for i, step in enumerate((0, 1, 2, 1, 0, -1, -2, -1)):
        k = 0 if lfe_only else step
        values = (1600 * k, -800 * k, 0, 30000 if i % 4 < 2 else -30000, 200 * k, 0)
        block.extend(pack(*(v / 32768 for v in values)) if bad_tail else pack(*values))
    data = bytearray(START * stride) + (block * (COUNT // 8 + 1))[:COUNT * stride]
    if bad_tail:
        struct.pack_into("<f", data, len(data) - stride + 3 * width, float("nan"))
    body = b"WAVEfmt " + struct.pack("<I", len(fmt)) + fmt + struct.pack("<4sI", b"data", len(data)) + data
    return b"RIFF" + struct.pack("<I", len(body)) + body


class GainPlanCliTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="private_plan_62 ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "studio D08.wav"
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

    def report(self, *args):
        _, files = self.export(("loudness",), *self.crop, *args, "--quiet")
        report = json.loads(files["loudness"])
        self.assertEqual(set(report["gain_plan"]), set(FIELDS))
        return report

    def test_inspection_defaults_and_inclusive_control_limits(self):
        before = self.snapshot()
        opts = (*self.crop, "--inspect", "--loudness-range", "--loudness-mode", "program")
        base = json.loads(self.invoke(*opts))
        for target, maximum in ((-70, -30), (-23.5, None), (0, 0), (-14, -.25)):
            controls = (TARGET, target) if maximum is None else (CEILING, maximum, TARGET, target)
            extra = json.loads(self.invoke(*opts, *controls))
            expected = -1 if maximum is None else maximum
            self.assertEqual(extra["loudness"].pop("target_lufs"), target)
            self.assertEqual(extra["loudness"].pop("ceiling_dbtp"), expected)
            self.assertEqual(extra, base)
            plan = self.report(*controls, "--loudness-mode", "program")["gain_plan"]
            self.assertEqual((plan["target_lufs"], plan["ceiling_dbtp"]), (target, expected))
            self.assertLessEqual(plan["estimated_peak_dbtp"], expected + 1e-9)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.report(TARGET, -23), self.report(TARGET, -23, CEILING, -1))

    def test_peak_scope_follows_signal_pair_or_program_including_lfe(self):
        _, files = self.export(("true-peaks",), *self.crop, "--quiet")
        peaks = {row["speaker"]: float(row["true_peak_dbtp"])
                 for row in csv.DictReader(files["true-peaks"].decode().splitlines())}
        self.assertGreater(peaks["LFE"], 0)
        opts = ("--pair", "FR,FL", "--channel", "mid", TARGET, -23)
        expected = {"signal": peaks["FL"] - 20 * math.log10(4), "pair": peaks["FL"],
                    "program": peaks["LFE"]}
        for mode, level in expected.items():
            info = self.report(*opts, "--loudness-mode", mode)
            plan = info["gain_plan"]
            self.assertAlmostEqual(plan["input_peak_dbtp"], level, places=8)
            self.assertIs(plan["peak_limited"], mode == "program")
            self.assertAlmostEqual(plan["estimated_peak_dbtp"], level + plan["gain_db"], places=8)
            if mode == "program":
                self.assertAlmostEqual(plan["estimated_peak_dbtp"], -1, places=8)
                self.assertLess(plan["estimated_lufs"], -23)
            else:
                self.assertAlmostEqual(plan["estimated_lufs"], -23, places=8)

    def test_silence_short_selection_and_only_lfe_have_no_gain(self):
        for settings, has_peak in ((("--channel", "FC"), False),
                                   (("--channel", "FL", "--end-sample", START + 32), True),
                                   (("--loudness-mode", "program"), True)):
            if settings[0] == "--loudness-mode":
                self.source.write_bytes(recording(lfe_only=True))
            info = self.report(*settings, TARGET, -17, CEILING, -2.5)
            self.assertIsNone(info["integrated_lufs"])
            plan = info["gain_plan"]
            self.assertEqual((plan["target_lufs"], plan["ceiling_dbtp"]), (-17, -2.5))
            self.assertIs(plan["peak_limited"], False)
            if has_peak:
                self.assertTrue(math.isfinite(plan["input_peak_dbtp"]))
            else:
                self.assertIsNone(plan["input_peak_dbtp"])
            for field in FIELDS[3:-1]:
                self.assertIsNone(plan[field], field)

    def test_report_only_addition_preserves_audio_plot_history_and_status(self):
        ref = self.root / "reference.wav"
        ref.write_bytes(recording())
        args = (*self.crop, "--channel", "side", "--pair", "SR,FL", "--summary",
                "--loudness-mode", "program", "--loudness-range", "--noise-range", "0:1024",
                "--reference", ref, "--reference-channel", "FC", "--check-error", .001,
                "--error-gap", 2, "--embed-cues", "errors", "--mark-errors", "--ceiling-db", -3,
                "--fft", 1024, "--hop", 512, "--max-width", 4, "--max-height", 8,
                "--min-hz", 875, "--max-hz", 1125, "--columns", 16, "--fundamental-hz", 250)
        baseline, plain = self.export(PEERS, *args, code=3)
        controls = (TARGET, -23, CEILING, -6)
        summary, measured = self.export(PEERS, *args, *controls, code=3)
        self.assertEqual(summary, baseline)
        old = json.loads(plain.pop("loudness"))
        report = json.loads(measured.pop("loudness"))
        plan = report.pop("gain_plan")
        self.assertEqual(report, old)
        self.assertEqual(plan, self.report(*controls, "--loudness-mode", "program")["gain_plan"])
        self.assertAlmostEqual(plan["estimated_peak_dbtp"], -6, places=8)
        for name, data in plain.items():
            self.assertEqual(measured[name], data, name)

    def test_dependencies_numerics_and_destination_safety(self):
        help_text = subprocess.check_output([BINARY, "--help"], text=True, timeout=10)
        old = self.root / "report.json"
        old.write_bytes(b"preserve this report")
        for flag in (TARGET, CEILING):
            self.assertIn(flag, help_text)
            self.invoke("--inspect", flag, code=2)
        for flags in (("--inspect", CEILING, -2), ("--loudness", old, CEILING, -1),
                      ("--inspect", TARGET, -20, TARGET, -21),
                      ("--inspect", TARGET, -15, CEILING, -3, CEILING, -4),
                      ("--summary", TARGET, -23), ("--true-peaks", "peaks", TARGET, -23),
                      ("--loudness-plot", "plot", TARGET, -23),
                      ("--loudness-history", "ticks", TARGET, -23),
                      ("--audio", "new", TARGET, -23)):
            self.invoke(*flags, code=2)
        for flag, values in ((TARGET, ("", "-70.001", ".01", "nan", "1e500", "-20LUFS")),
                             (CEILING, ("", "-30.001", ".01", "-inf", "-3dB", "1,1"))):
            for value in values:
                prefix = (TARGET, -23) if flag == CEILING else ()
                self.invoke("--loudness", old, "--force", *prefix, flag, value, code=2)
        args = (TARGET, -23, "--summary", "--loudness")
        self.invoke(*args, old, "--audio", "new", code=1)
        self.invoke(*args, self.source, "--force", code=1)
        self.invoke(*args, old, "--true-peaks", "./report.json", "--force", code=1)
        self.invoke(*args, old, "--loudness-plot", "missing/file", "--force", code=1)
        self.source.write_bytes(recording(bad_tail=True))
        message = self.invoke(*args, old, "--force", "--allow-float", "--loudness-mode", "program",
                              "--loudness-history", "ticks", code=1)
        self.assertIn(f"sample {START + COUNT - 1}", message)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
