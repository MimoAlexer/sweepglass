"""Mel table CLI, including sparse bin selections and coexistence with exports."""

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
FLAG, BANDS = "--mel", "--mel-bands"
HEADER = "frame,start_sample,time_s,band,lower_hz,center_hz,upper_hz,bins,power,rms,rms_dbfs"
START, COUNT, RATE = 17, 3307, 8192
PEERS = ("png", "plot", "peaks", "tracks", "features", "spectrum", "psd", "pitch",
         "events", "labels", "stereo", "coherence", "channel-stats", "waveform",
         "envelope", "delay", "bands", "band-plot", "flux", "onsets", "onset-labels",
         "harmonics", "notes", "note-labels", "midi", "cues", "audio", "aligned-audio",
         "noise-profile", "band-audio", "residual-audio", "float-audio", "matrix", "complex-matrix", "npz",
         "compare", "compare-frames", "pair-audio", "difference-audio", "compare-summary",
         "error-ranges", "error-labels", "loudness", "loudness-history", "loudness-plot", "true-peaks",
         "normalized-audio")


def recording(broken=False):
    tag, stride, bits = (3, 8, 32) if broken else (1, 4, 16)
    fmt = struct.pack("<HHIIHH", tag, 2, RATE, RATE * stride, stride, bits)
    data = bytearray()
    for i in range(-START, COUNT):
        left = (0, 4096, 8192, 4096, 0, -4096, -8192, -4096)[i % 8]
        left += (i * 73 % 301) - 150
        # The second input channel is silent unless testing late rejection.
        if broken:
            right = float("nan") if i == 3199 else 0
            data.extend(struct.pack("<ff", left / 32768, right))
        else:
            data.extend(struct.pack("<hh", left, 0))
    body = b"WAVEfmt " + struct.pack("<I", len(fmt)) + fmt + struct.pack("<4sI", b"data", len(data)) + data
    return b"RIFF" + struct.pack("<I", len(body)) + body


class MelCliTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="private_spectral_Q87 ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "input_M47.wav"
        self.source.write_bytes(recording())
        self.grid = ("--start-sample", START, "--fft", 256, "--hop", 128)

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
        data = json.loads(self.invoke(*self.grid, *args, "--inspect"))
        self.assertEqual(self.snapshot(), before)
        return data

    def table(self, *args):
        _, files = self.export(("mel",), *self.grid, *args, "--quiet")
        data = files["mel"]
        self.assertEqual(data.splitlines()[0].decode(), HEADER)
        return list(csv.DictReader(data.decode().splitlines()))

    def test_standalone_defaults_frame_metadata_and_support_count(self):
        path = self.root / "bands A42.csv"
        args = ("--channel", 1, "--min-hz", 128, "--max-hz", 2048)
        self.assertIn(path.name.encode(), self.invoke(*self.grid, *args, FLAG, path))
        plan = self.plan(*args)
        self.assertEqual(plan, self.plan(*args, BANDS, 40))
        _, paired = self.export(("mel", "features"), *self.grid, *args, BANDS, 40, "--quiet")
        self.assertEqual(path.read_bytes(), paired["mel"])
        rows = list(csv.DictReader(paired["mel"].decode().splitlines()))
        features = list(csv.DictReader(paired["features"].decode().splitlines()))
        self.assertEqual(len(rows), len(features) * 40)
        self.assertEqual(plan["csv"]["mel_rows"], len(rows))
        for frame, reference in enumerate(features):
            block = rows[40 * frame:40 * (frame + 1)]
            self.assertEqual([int(row["band"]) for row in block], list(range(40)))
            self.assertAlmostEqual(float(block[0]["lower_hz"]), 128, places=8)
            self.assertAlmostEqual(float(block[-1]["upper_hz"]), 2048, places=8)
            empty = sum(int(row["bins"]) == 0 for row in block)
            self.assertEqual(empty, plan["csv"]["mel_empty_bands"])
            for row in block:
                for name in ("frame", "start_sample", "time_s"):
                    self.assertEqual(row[name], reference[name])
                lo, mid, hi = (float(row[k]) for k in ("lower_hz", "center_hz", "upper_hz"))
                self.assertTrue(lo < mid < hi)
        self.assertTrue(any(float(row["power"]) > 0 for row in rows))

    def test_underresolved_two_three_and_one_selected_bin(self):
        short = ("--end-sample", START + 17, "--min-hz", 128)
        two = (*short, "--max-hz", 160, BANDS, 256)
        plan = self.plan(*two)
        self.assertEqual(plan["stft"]["frames"], 1)
        self.assertEqual((plan["csv"]["mel_rows"], plan["csv"]["mel_empty_bands"]), (256, 256))
        data = self.table(*two)
        self.assertEqual([int(row["band"]) for row in data], list(range(256)))
        for row in data:
            self.assertEqual((int(row["bins"]), float(row["power"]), float(row["rms"])), (0, 0, 0))
            self.assertEqual(row["rms_dbfs"], "-inf")
        three = (*short, "--max-hz", 192, BANDS, 1)
        one, = self.table(*three)
        self.assertEqual((one["band"], one["bins"]), ("0", "1"))
        self.assertTrue(math.isfinite(float(one["rms_dbfs"])))
        silent, = self.table(*three, "--channel", 2)
        self.assertEqual((silent["bins"], silent["rms_dbfs"]), ("1", "-inf"))
        self.assertEqual(self.plan(*three, "--channel", 2)["csv"]["mel_empty_bands"], 0)
        for args in (("--max-hz", 0), (*short, "--max-hz", 128, BANDS, 1)):
            csv_plan = self.plan(*args)["csv"]
            self.assertIsNone(csv_plan["mel_rows"])
            self.assertIsNone(csv_plan["mel_empty_bands"])
            self.invoke(*self.grid, *args, FLAG, "bad", "--features", "peer", code=2)

    def test_all_prior_files_and_primary_summary_survive_combined_export(self):
        reference = self.root / "reference.wav"
        reference.write_bytes(recording())
        args = (*self.grid, "--channel", "side", "--pair", "1,2", "--summary",
                "--loudness-mode", "program", "--loudness-range", "--target-lufs", -23,
                "--noise-range", "0:256", "--reference", reference, "--reference-channel", 2,
                "--check-error", .001, "--error-gap", 2, "--embed-cues", "errors", "--mark-errors",
                "--max-width", 4, "--max-height", 8, "--columns", 16, "--fundamental-hz", 256,
                "--refine", "--phase", "--reassign", "--log-frequency", "--floor-db", -20)
        first, plain = self.export(PEERS, *args, code=3)
        second, measured = self.export((*PEERS, "mel"), *args, BANDS, 19, code=3)
        self.assertEqual(first, second)
        for name, data in plain.items():
            self.assertEqual(measured[name], data, name)
        _, standalone = self.export(("mel",), *self.grid, "--channel", "side", BANDS, 19, "--quiet")
        self.assertEqual(measured["mel"], standalone["mel"])

    def test_controls_require_a_consumer_and_protect_all_destinations(self):
        page = subprocess.check_output([BINARY, "--help"], text=True, timeout=10)
        for name in (FLAG, BANDS):
            self.assertIn(name, page)
            self.invoke(name, code=2)
        old = self.root / "existing.csv"
        old.write_bytes(b"keep table")
        for opts in ((FLAG, ""), (FLAG, "a", FLAG, "b"), (FLAG, "a", "--inspect"),
                     (BANDS, 10, "--summary"), (BANDS, 1, "--bands", "out"),
                     (BANDS, 3, BANDS, 4, "--inspect"), (FLAG, "out", "--bands-per-octave", 3),
                     (FLAG, "out", "--reassign"), (FLAG, "out", "--phase")):
            self.invoke(*opts, code=2)
        for invalid in ("", 0, -1, 257, 2.5, "5Hz", 1 << 64):
            self.invoke(FLAG, old, "--force", BANDS, invalid, code=2)
        self.invoke(FLAG, old, "--summary", "--audio", "new", code=1)
        self.invoke(FLAG, self.source, "--force", code=1)
        self.invoke(FLAG, old, "--bands", "./existing.csv", "--force", code=1)
        self.invoke(FLAG, old, "--features", "missing/peer", "--force", code=1)
        self.invoke(*self.grid, FLAG, old, "--force", BANDS, 1, "--quiet")
        self.assertEqual(len(old.read_bytes().splitlines()), 1 + self.plan()["stft"]["frames"])

    def test_bad_last_window_does_not_publish_partial_tables(self):
        self.source.write_bytes(recording(broken=True))
        old = self.root / "prior.csv"
        old.write_bytes(b"preserve me")
        flags = (*self.grid, "--allow-float", "--channel", 1, FLAG, old, "--force")
        for extra in ((), ("--summary", "--features", "new", "--png", "image")):
            issue = self.invoke(*flags, *extra, code=1)
            self.assertIn(f"sample {START + 3199}", issue)
            self.assertIn("channel 2", issue)
        self.invoke(*flags, "--end-sample", START + 3199, "--quiet")
        self.assertEqual(old.read_bytes().splitlines()[0].decode(), HEADER)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
