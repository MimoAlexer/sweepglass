"""MFCC opt-in flags, table layout, peer independence and safe publication."""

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
FLAG, BANDS, NCOEFF, FLOOR = "--mfcc", "--mel-bands", "--mfcc-count", "--mfcc-floor-db"
START, COUNT, RATE = 17, 3307, 8192
PEERS = ("png", "plot", "peaks", "tracks", "features", "spectrum", "psd", "pitch",
         "events", "labels", "stereo", "coherence", "channel-stats", "waveform",
         "envelope", "delay", "bands", "band-plot", "flux", "onsets", "onset-labels",
         "harmonics", "notes", "note-labels", "midi", "cues", "audio", "aligned-audio",
         "noise-profile", "band-audio", "residual-audio", "float-audio", "matrix", "complex-matrix", "npz",
         "compare", "compare-frames", "pair-audio", "difference-audio", "compare-summary",
         "error-ranges", "error-labels", "loudness", "loudness-history", "loudness-plot", "true-peaks",
         "normalized-audio", "mel")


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


class MfccCliTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="private_cepstra_D39 ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "input_M47.wav"
        self.source.write_bytes(recording())
        self.grid = ("--start-sample", START, "--fft", 256, "--hop", 128)

    def snapshot(self):
        return {p.name: (p.stat().st_ino, p.stat().st_mtime_ns,
                         sorted(item.name for item in p.iterdir()) if p.is_dir() else p.read_bytes())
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

    def coefficients(self, data, expected):
        rows = list(csv.reader(data.decode("utf-8").splitlines()))
        header = ["frame", "start_sample", "time_s"] + [f"c{i}" for i in range(expected)]
        self.assertEqual(rows[0], header)
        for i, row in enumerate(rows[1:]):
            self.assertEqual(len(row), len(header))
            self.assertEqual(int(row[0]), i)
            self.assertTrue(all(math.isfinite(float(v)) for v in row[3:]))
        return rows[1:]

    def test_resolved_defaults_and_per_frame_columns(self):
        path = self.root / "coefficients X43.csv"
        self.assertIn(path.name.encode(), self.invoke(*self.grid, FLAG, path))
        plan = self.plan()
        controls = (BANDS, 40, NCOEFF, 13, FLOOR, -100)
        self.assertEqual(plan, self.plan(*controls))
        self.assertEqual(plan["csv"]["mfcc_coefficients"], 13)
        self.assertEqual(plan["csv"]["mfcc_floor_db"], -100)
        self.assertEqual(plan["csv"]["mfcc_rows"], plan["stft"]["frames"])
        _, files = self.export(("mfcc", "features"), *self.grid, *controls, "--quiet")
        self.assertEqual(path.read_bytes(), files["mfcc"])
        rows = self.coefficients(files["mfcc"], 13)
        feature_rows = list(csv.reader(files["features"].decode().splitlines()))[1:]
        self.assertEqual([r[:3] for r in rows], [r[:3] for r in feature_rows])
        self.assertEqual(len(rows), plan["csv"]["mfcc_rows"])
        for bands in (1, 7, 13, 14, 256):
            n = min(bands, 13)
            self.assertEqual(self.plan(BANDS, bands)["csv"]["mfcc_coefficients"], n)
            _, alone = self.export(("mfcc",), *self.grid, BANDS, bands, "--quiet")
            self.assertEqual(len(self.coefficients(alone["mfcc"], n)), len(rows))

    def test_wide_padded_frame_and_silent_or_empty_filters(self):
        crop = ("--end-sample", START + 117, BANDS, 256)
        controls = (*crop, NCOEFF, 256, FLOOR, -240)
        plan = self.plan(*controls)["csv"]
        self.assertEqual((plan["mfcc_rows"], plan["mfcc_coefficients"], plan["mfcc_floor_db"]),
                         (1, 256, -240))
        self.assertGreater(plan["mel_empty_bands"], 0)
        _, wide = self.export(("mfcc",), *self.grid, *controls, "--quiet")
        row, = self.coefficients(wide["mfcc"], 256)
        self.assertTrue(any(float(v) != 0 for v in row[4:]))
        _, small = self.export(("mfcc",), *self.grid, *crop, NCOEFF, 5, FLOOR, -240, "--quiet")
        self.assertEqual(self.coefficients(small["mfcc"], 5)[0], row[:8])
        for extra in (("--channel", 2), ("--min-hz", 128, "--max-hz", 160)):
            for floor in (-240, -93.75, 0):
                _, output = self.export(("mfcc",), *self.grid, *crop, *extra, NCOEFF, 256,
                                        FLOOR, floor, "--quiet")
                silent, = self.coefficients(output["mfcc"], 256)
                self.assertTrue(all(float(v) == 0 for v in silent[4:]))
                self.assertEqual(float(silent[3]) == 0, floor == 0)

    def test_status_three_keeps_all_prior_files_including_mel(self):
        reference = self.root / "reference.wav"
        reference.write_bytes(recording())
        args = (*self.grid, "--channel", "side", "--pair", "1,2", "--summary",
                "--loudness-mode", "program", "--loudness-range", "--target-lufs", -23,
                "--noise-range", "0:256", "--reference", reference, "--reference-channel", 2,
                "--check-error", .001, "--error-gap", 2, "--embed-cues", "errors", "--mark-errors",
                "--max-width", 4, "--max-height", 8, "--columns", 16, "--fundamental-hz", 256,
                "--refine", "--phase", "--reassign", "--log-frequency", "--floor-db", -20, BANDS, 19)
        first, plain = self.export(PEERS, *args, code=3)
        controls = (NCOEFF, 17, FLOOR, -83.5)
        second, combined = self.export((*PEERS, "mfcc"), *args, *controls, code=3)
        self.assertEqual(first, second)
        for name, data in plain.items():
            self.assertEqual(combined[name], data, name)
        _, solo = self.export(("mfcc",), *self.grid, "--channel", "side", BANDS, 19,
                              *controls, "--quiet")
        self.assertEqual(combined["mfcc"], solo["mfcc"])
        self.coefficients(solo["mfcc"], 17)
        self.assertEqual(len(plain["mel"].splitlines()) - 1, self.plan(BANDS, 19)["csv"]["mel_rows"])

    def test_one_bin_plan_dependencies_and_invalid_values(self):
        help_text = subprocess.check_output([BINARY, "--help"], text=True, timeout=10)
        for option in (FLAG, BANDS, NCOEFF, FLOOR):
            self.assertIn(option, help_text)
            self.invoke(option, code=2)
        one = ("--max-hz", 0, BANDS, 5, NCOEFF, 4, FLOOR, -85)
        plan = self.plan(*one)["csv"]
        self.assertIsNone(plan["mfcc_rows"])
        self.assertEqual((plan["mfcc_coefficients"], plan["mfcc_floor_db"]), (4, -85))
        self.invoke(*self.grid, *one, FLAG, "invalid", "--features", "new", code=2)
        for options in ((FLAG, ""), (FLAG, "a", FLAG, "b"), (FLAG, "new", "--inspect"),
                        (NCOEFF, 1, "--mel", "mel"), (FLOOR, -95, "--mel", "mel"),
                        (NCOEFF, 1, "--summary"), (FLOOR, -95, "--peaks", "out"),
                        (NCOEFF, 4, BANDS, 3, "--inspect"), (FLOOR, 0, FLOOR, -90, "--inspect"),
                        (FLAG, "out", NCOEFF, 3, NCOEFF, 4), (FLAG, "out", "--phase")):
            self.invoke(*options, code=2)
        for option, invalid in ((BANDS, (0, 257)), (NCOEFF, ("", 0, -1, 41, 2.5, "4e1", 1 << 64)),
                                (FLOOR, ("", "-240.001", ".001", "nan", "-inf", "1e999", "-80dB"))):
            for value in invalid:
                self.invoke(FLAG, "new", option, value, code=2)

    def test_destination_permissions_aliases_and_failed_final_frame(self):
        prior = self.root / "prior.csv"
        prior.write_bytes(b"keep table")
        args = (*self.grid, "--summary", FLAG)
        self.invoke(*args, prior, "--mel", "new", code=1)
        self.invoke(*args, self.source, "--force", code=1)
        self.invoke(*args, prior, "--mel", "./prior.csv", "--force", code=1)
        self.invoke(*args, prior, "--mel", "missing/path", "--force", code=1)
        closed = self.root / "restricted"
        closed.mkdir(mode=0o500)
        self.invoke(*args, closed, "--force", code=1)
        if not os.access(closed, os.W_OK):
            self.invoke(*args, closed / "new", "--mel", prior, "--force", code=1)
        self.source.write_bytes(recording(broken=True))
        options = (*self.grid, "--allow-float", "--channel", 1, FLAG, prior, "--force")
        for extra in ((), ("--summary", "--mel", "new", "--png", "image")):
            issue = self.invoke(*options, *extra, code=1)
            self.assertIn(f"sample {START + 3199}", issue)
        self.invoke(*options, "--end-sample", START + 3199, "--quiet")
        self.assertTrue(self.coefficients(prior.read_bytes(), 13))


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
