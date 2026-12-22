"""Exercise true-peak tables through the public CLI, including shared reads."""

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
TABLE = "true-peaks"
FLAG = "--" + TABLE
HEADER = ("channel,speaker,start_sample,end_sample_exclusive,samples,sample_peak,sample_peak_dbfs,"
          "sample_peak_sample,true_peak,true_peak_dbtp,true_peak_sample,true_peak_quarter,"
          "true_peak_time_s,over_full_scale")
RATE, START, COUNT = 8003, 17, 3259
SPEAKERS = ["FL", "FR", "FC", "LFE", "SL", "SR"]
PEERS = ("png", "plot", "peaks", "tracks", "features", "spectrum", "psd", "pitch",
         "events", "labels", "stereo", "coherence", "channel-stats", "waveform",
         "envelope", "delay", "bands", "band-plot", "flux", "onsets", "onset-labels",
         "harmonics", "notes", "note-labels", "midi", "cues", "audio", "aligned-audio",
         "noise-profile", "band-audio", "residual-audio", "float-audio", "matrix", "complex-matrix", "npz",
         "compare", "compare-frames", "pair-audio", "difference-audio", "compare-summary",
         "error-ranges", "error-labels", "loudness", "loudness-history", "loudness-plot")


def recording(mask=0x60f, bad_tail=False):
    width = 4 if bad_tail else 2
    stride = 6 * width
    fmt = struct.pack("<HHIIHHHHII", 0xfffe, 6, RATE, RATE * stride, stride, 8 * width,
                      22, 8 * width, mask, 3 if bad_tail else 1)
    fmt += bytes.fromhex("0000 1000 8000 00aa00389b71")
    # FL has intersample overs, FC is silent, and LFE peaks at the last
    # selected sample after the last complete FFT window. The outer samples
    # must affect neither signal values nor interpolation at the boundaries.
    pack = struct.Struct("<6f" if bad_tail else "<6h").pack
    def frame(*values):
        return pack(*(v / 32768 for v in values)) if bad_tail else pack(*values)

    outside = frame(*([-32768] * 6))
    block = b"".join(frame(30000 if i % 4 < 2 else -30000, k * 4000, 0, 0, k * 600, k * -1700)
                     for i, k in enumerate((0, 1, 2, 1, 0, -1, -2, -1)))
    data = outside * START + (block * (COUNT // 8 + 1))[:(COUNT - 1) * stride]
    data += frame(-30000, -32768, 0, float("nan") if bad_tail else 16384, 0, 0) + outside
    body = b"WAVEfmt " + struct.pack("<I", len(fmt)) + fmt + struct.pack("<4sI", b"data", len(data)) + data
    return b"RIFF" + struct.pack("<I", len(body)) + body


def rows(data):
    return list(csv.DictReader(data.decode("utf-8").splitlines()))


class TruePeakCliTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="private_peaks_62 ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "studio D08.wav"
        self.source.write_bytes(recording())
        self.crop = ("--start-sample", START, "--end-sample", START + COUNT)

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

    def test_standalone_matches_stored_channels_and_sample_meter(self):
        before = self.snapshot()
        plan = json.loads(self.invoke(*self.crop, "--inspect"))
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(plan["csv"]["true_peak_rows"], 6)
        self.assertEqual(plan["csv"]["channel_stats_rows"], 6)
        self.assertGreater(plan["stft"]["ignored_tail_samples"], 0)
        table = self.root / "peaks Q18.csv"
        self.assertIn(table.name.encode(), self.invoke(*self.crop, FLAG, table))
        data = table.read_bytes()
        self.assertEqual(data.splitlines()[0].decode(), HEADER)
        _, files = self.export((TABLE, "channel-stats"), *self.crop, "--quiet", "--channel", "FC")
        self.assertEqual(files[TABLE], data)
        peaks, stats = rows(data), rows(files["channel-stats"])
        self.assertEqual([p["speaker"] for p in peaks], SPEAKERS)
        self.assertEqual(len(stats), 6)
        for index, (p, s) in enumerate(zip(peaks, stats), 1):
            self.assertEqual(int(p["channel"]), index)
            for key in ("channel", "speaker", "start_sample", "end_sample_exclusive", "samples"):
                self.assertEqual(p[key], s[key])
            self.assertEqual(p["sample_peak_sample"], s["peak_sample"])
            self.assertEqual(float(p["sample_peak"]), float(s["peak"]))
            self.assertAlmostEqual(float(p["sample_peak_dbfs"]), float(s["peak_dbfs"]), places=9)
            i, q = int(p["true_peak_sample"]), int(p["true_peak_quarter"])
            self.assertIn(q, range(4))
            self.assertTrue(4 * START <= 4 * i + q <= 4 * (START + COUNT - 1))
            self.assertRegex(p["true_peak_time_s"], r"^[0-9]+\.[0-9]{12}$")
            self.assertAlmostEqual(float(p["true_peak_time_s"]), (i + q / 4) / RATE, places=11)
            level = float(p["true_peak"])
            self.assertEqual(p["over_full_scale"], "1" if level > 1 else "0")
            if level > 0:
                self.assertTrue(math.isfinite(float(p["true_peak_dbtp"])))
        self.assertEqual(peaks[0]["over_full_scale"], "1")
        self.assertEqual(float(peaks[2]["true_peak"]), 0)
        self.assertEqual((peaks[2]["sample_peak_dbfs"], peaks[2]["true_peak_dbtp"]), ("-inf", "-inf"))
        self.assertEqual(float(peaks[3]["sample_peak"]), .5)
        for row in (peaks[1], peaks[3]):
            self.assertEqual(int(row["sample_peak_sample"]), START + COUNT - 1)

    def test_unmasked_single_sample_and_rates_outside_loudness_limits(self):
        for rate, channels in ((7999, 1), (384001, 2)):
            with wave.open(str(self.source), "wb") as stream:
                stream.setparams((channels, 2, rate, 0, "NONE", "not compressed"))
                stream.writeframes(struct.pack("<h", -32768) * channels)
            plan = json.loads(self.invoke("--inspect"))
            self.assertIs(plan["loudness"]["supported_rate"], False)
            self.assertEqual(plan["csv"]["true_peak_rows"], channels)
            _, files = self.export((TABLE,), "--quiet")
            peaks = rows(files[TABLE])
            self.assertEqual(len(peaks), channels)
            for p in peaks:
                self.assertEqual(p["speaker"], "")
                self.assertEqual((p["true_peak_sample"], p["true_peak_quarter"]), ("0", "0"))
                self.assertEqual(float(p["true_peak"]), 1)
                self.assertEqual(p["over_full_scale"], "0")
        self.source.write_bytes(recording(mask=0x8000020f))
        _, files = self.export((TABLE,), *self.crop, "--quiet")
        self.assertEqual([r["speaker"] for r in rows(files[TABLE])], SPEAKERS[:-1] + [""])

    def test_pair_and_loudness_routes_do_not_filter_or_reorder_rows(self):
        _, plain = self.export((TABLE,), *self.crop, "--quiet")
        for mode in ("signal", "pair", "program"):
            args = (*self.crop, "--loudness-mode", mode, "--pair", "SR,FL", "--channel", "side")
            _, combined = self.export((TABLE, "loudness", "loudness-plot"), *args, "--quiet")
            self.assertEqual(combined[TABLE], plain[TABLE], mode)
            _, routed = self.export(("loudness",), *args, "--quiet")
            self.assertEqual(combined["loudness"], routed["loudness"], mode)

    def test_coexport_preserves_all_prior_files_and_status_three(self):
        reference = self.root / "original.wav"
        reference.write_bytes(recording())
        args = (*self.crop, "--channel", "side", "--pair", "SR,FL", "--summary",
                "--loudness-mode", "program", "--loudness-range", "--noise-range", "0:256",
                "--reference", reference, "--reference-channel", "FC", "--check-error", .001,
                "--error-gap", 2, "--embed-cues", "errors", "--mark-errors",
                "--fft", 256, "--hop", 128, "--max-width", 4, "--max-height", 8,
                "--columns", 16, "--fundamental-hz", 250)
        first, plain = self.export(PEERS, *args, code=3)
        second, measured = self.export((*PEERS, TABLE), *args, code=3)
        self.assertEqual(first, second)
        for name, data in plain.items():
            self.assertEqual(measured[name], data, name)
        _, standalone = self.export((TABLE,), *self.crop, "--quiet")
        self.assertEqual(measured[TABLE], standalone[TABLE])

    def test_usage_errors_preserve_aliases_and_existing_files(self):
        self.assertIn(FLAG, subprocess.check_output([BINARY, "--help"], text=True, timeout=10))
        old = self.root / "existing.csv"
        old.write_bytes(b"prior")
        for args in ((), ("",), ("out", "--inspect"), ("out", FLAG, "again"),
                     ("out", "--loudness-mode", "program"), ("out", "--loudness-range"),
                     ("out", "--pair", "FL,SR"), ("out", "--columns", 10)):
            self.invoke(FLAG, *args, code=2)
        self.invoke(FLAG, old, "--summary", "--channel-stats", "new", code=1)
        self.invoke(FLAG, self.source, "--force", code=1)
        for option in ("--channel-stats", "--peaks", "--loudness", "--audio"):
            self.invoke(FLAG, old, option, "./existing.csv", "--force", code=1)
        self.invoke(FLAG, old, "--channel-stats", "missing/peer", "--summary", "--force", code=1)
        try:
            os.link(self.source, self.root / "alias")
        except (OSError, NotImplementedError) as error:
            self.skipTest(f"hard links unavailable: {error}")
        self.invoke(FLAG, "alias", "--force", code=1)

    def test_late_invalid_float_on_unselected_channel_cancels_exports(self):
        self.source.write_bytes(recording(bad_tail=True))
        args = (*self.crop, "--allow-float", "--channel", "FL", "--fft", 256, "--hop", 128)
        self.invoke(*args, "--features", "frames", "--quiet")
        old = self.root / "old.csv"
        old.write_bytes(b"old table")
        for extra in ((), ("--features", "frames", "--summary", "--channel-stats", "new",
                          "--loudness-mode", "program", "--loudness", "report")):
            problem = self.invoke(*args, FLAG, old, "--force", *extra, code=1)
            self.assertIn(f"sample {START + COUNT - 1}", problem)
            self.assertIn("channel 4", problem)
        self.invoke(*self.crop[:2], "--end-sample", START + COUNT - 1, FLAG, old,
                    "--allow-float", "--quiet", "--force")
        self.assertEqual(len(rows(old.read_bytes())), 6)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
