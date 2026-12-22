"""CLI checks for delayed MFCC derivatives and completion of the last frames."""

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
NAME, FLAG, RADIUS = "mfcc-deltas", "--mfcc-deltas", "--delta-radius"
BANDS, NCOEFF, FLOOR = "--mel-bands", "--mfcc-count", "--mfcc-floor-db"
START, COUNT, RATE = 17, 3307, 8192
PEERS = ("png", "plot", "peaks", "tracks", "features", "spectrum", "psd", "pitch",
         "events", "labels", "stereo", "coherence", "channel-stats", "waveform",
         "envelope", "delay", "bands", "band-plot", "flux", "onsets", "onset-labels",
         "harmonics", "notes", "note-labels", "midi", "cues", "audio", "aligned-audio",
         "noise-profile", "band-audio", "residual-audio", "float-audio", "matrix", "complex-matrix", "npz",
         "compare", "compare-frames", "pair-audio", "difference-audio", "compare-summary",
         "error-ranges", "error-labels", "loudness", "loudness-history", "loudness-plot", "true-peaks",
         "normalized-audio", "mel", "mfcc", "mel-png", "mel-plot")


def recording(broken=False):
    tag, stride, bits = (3, 8, 32) if broken else (1, 4, 16)
    fmt = struct.pack("<HHIIHH", tag, 2, RATE, RATE * stride, stride, bits)
    data = bytearray()
    for i in range(-START, COUNT):
        left = (0, 4096, 8192, 4096, 0, -4096, -8192, -4096)[i % 8]
        left += (i * 73 % 301) - 150
        left //= (1, 8, 2, 4, 1, 3)[(i // 256) % 6]
        # The second input channel is silent unless testing late rejection.
        if broken:
            right = float("nan") if i == 3199 else 0
            data.extend(struct.pack("<ff", left / 32768, right))
        else:
            data.extend(struct.pack("<hh", left, 0))
    body = b"WAVEfmt " + struct.pack("<I", len(fmt)) + fmt + struct.pack("<4sI", b"data", len(data)) + data
    return b"RIFF" + struct.pack("<I", len(body)) + body


class MfccDeltaCliTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="private_delta_E39 ")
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

    def rows(self, data, count):
        table = list(csv.reader(data.decode("utf-8").splitlines()))
        names = [f"{prefix}{i}" for prefix in ("d", "dd") for i in range(count)]
        self.assertEqual(table[0], ["frame", "start_sample", "time_s", *names])
        for i, row in enumerate(table[1:]):
            self.assertEqual(len(row), 3 + 2 * count)
            self.assertEqual((int(row[0]), int(row[1])), (i, START + i * 128))
            self.assertTrue(all(math.isfinite(float(item)) for item in row[3:]))
        return table[1:]

    def test_standalone_defaults_and_radius_sixteen_flush_the_entire_clip(self):
        path = self.root / "derivatives P51.csv"
        self.assertIn(path.name.encode(), self.invoke(*self.grid, FLAG, path))
        self.assertEqual(set(self.root.iterdir()), {path, self.source})
        plain = self.plan()
        self.assertEqual(plain, self.plan(RADIUS, 2))
        self.assertEqual(plain["csv"]["delta_radius"], 2)
        for radius in (1, 2, 16):
            plan = self.plan(RADIUS, radius)
            self.assertEqual(plan["csv"]["delta_radius"], radius)
            self.assertEqual(plan["csv"]["mfcc_delta_rows"], plan["csv"]["mfcc_rows"])
            _, files = self.export((NAME, "mfcc"), *self.grid, RADIUS, radius, "--quiet")
            actual = self.rows(files[NAME], 13)
            bases = list(csv.reader(files["mfcc"].decode().splitlines()))[1:]
            self.assertEqual(len(actual), plan["stft"]["frames"])
            self.assertEqual([r[:3] for r in actual], [r[:3] for r in bases])
            self.assertTrue(any(float(row[3]) != 0 for row in actual))
            self.assertTrue(any(float(row[16]) != 0 for row in actual))
            if radius == 2:
                self.assertEqual(path.read_bytes(), files[NAME])
            else:
                self.assertNotEqual(path.read_bytes(), files[NAME])

    def test_three_frames_replicate_each_pass_separately(self):
        # With radius 1 and exactly three frames the first and final
        # derivatives use one-sided differences divided by two.
        options = (*self.grid, "--end-sample", START + 512, BANDS, 5, NCOEFF, 1, FLOOR, -145)
        _, paired = self.export((NAME, "mfcc"), *options, RADIUS, 1, "--quiet")
        _, solo = self.export((NAME,), *options, RADIUS, 1, "--quiet")
        self.assertEqual(paired[NAME], solo[NAME])
        rows = self.rows(paired[NAME], 1)
        x, y, z = [float(row["c0"]) for row in csv.DictReader(paired["mfcc"].decode().splitlines())]
        a, b, c = (y - x) / 2, (z - x) / 2, (z - y) / 2
        self.assertEqual(len(rows), 3)
        for row, first, second in zip(rows, (a, b, c), ((b - a) / 2, (c - a) / 2, (c - b) / 2)):
            self.assertAlmostEqual(float(row[3]), first, places=9)
            self.assertAlmostEqual(float(row[4]), second, places=9)

    def test_wide_and_padded_clips_with_radius_larger_than_frame_count(self):
        wide = (BANDS, 256, NCOEFF, 256, FLOOR, -240, RADIUS, 16)
        for n in (13, 256, 512):
            options = ("--end-sample", START + n, *wide)
            _, files = self.export((NAME,), *self.grid, *options, "--quiet")
            rows = self.rows(files[NAME], 256)
            self.assertEqual(len(rows), self.plan(*options)["csv"]["mfcc_delta_rows"])
            if n < 512:
                self.assertEqual(len(rows), 1)
                self.assertTrue(all(float(v) == 0 for v in rows[0][3:]))
            else:
                self.assertTrue(any(float(v) != 0 for v in rows[-1][3:]))
        for route in (("--channel", 2), ("--min-hz", 128, "--max-hz", 160)):
            _, files = self.export((NAME,), *self.grid, BANDS, 7, *route, "--quiet")
            rows = self.rows(files[NAME], 7)
            self.assertTrue(all(float(v) == 0 for row in rows for v in row[3:]))

    def test_status_three_keeps_base_mfcc_mel_and_all_other_files(self):
        reference = self.root / "reference.wav"
        reference.write_bytes(recording())
        args = (*self.grid, "--channel", "side", "--pair", "1,2", "--summary",
                "--loudness-mode", "program", "--loudness-range", "--target-lufs", -23,
                "--noise-range", "0:256", "--reference", reference, "--reference-channel", 2,
                "--check-error", .001, "--error-gap", 2, "--embed-cues", "errors", "--mark-errors",
                "--max-width", 4, "--max-height", 8, "--columns", 16, "--fundamental-hz", 256,
                "--refine", "--phase", "--reassign", "--log-frequency", "--floor-db", -20, BANDS, 19, NCOEFF, 17, FLOOR, -83.5)
        first, plain = self.export(PEERS, *args, code=3)
        second, combined = self.export((*PEERS, NAME), *args, RADIUS, 3, code=3)
        self.assertEqual(first, second)
        for name, data in plain.items():
            self.assertEqual(combined[name], data, name)
        _, solo = self.export((NAME,), *self.grid, "--channel", "side", BANDS, 19, NCOEFF, 17,
                              FLOOR, -83.5, RADIUS, 3, "--quiet")
        self.assertEqual(combined[NAME], solo[NAME])
        self.assertEqual(len(self.rows(solo[NAME], 17)), len(plain["mfcc"].splitlines()) - 1)

    def test_controls_one_bin_selection_and_failed_publication(self):
        help_text = subprocess.check_output([BINARY, "--help"], text=True, timeout=10)
        for key in (FLAG, RADIUS):
            self.assertIn(key, help_text)
            self.invoke(key, code=2)
        plan = self.plan("--max-hz", 0, RADIUS, 16)["csv"]
        self.assertIsNone(plan["mfcc_delta_rows"])
        self.assertEqual(plan["delta_radius"], 16)
        for flags in ((FLAG, ""), (FLAG, "a", FLAG, "b"), (FLAG, "a", "--inspect"),
                      (FLAG, "a", "--max-hz", 0), (FLAG, "a", BANDS, 3, NCOEFF, 4),
                      (FLAG, "a", FLOOR, -241), (RADIUS, 2, "--mfcc", "base"),
                      (RADIUS, 2, "--mel", "bands"), (RADIUS, 2, "--summary"),
                      (RADIUS, 1, RADIUS, 2, "--inspect")):
            with self.subTest(options=flags):
                self.invoke(*flags, code=2)
        old = self.root / "old.csv"
        old.write_bytes(b"old derivatives")
        for value in ("", 0, -1, 17, 2.5, "1e1", 1 << 64):
            self.invoke(FLAG, old, "--force", RADIUS, value, code=2)
        self.invoke(FLAG, old, "--mfcc", "new", code=1)
        self.invoke(FLAG, self.source, "--force", code=1)
        self.invoke(FLAG, old, "--mfcc", "./old.csv", "--force", code=1)
        closed = self.root / "no-write"
        closed.mkdir(mode=0o500)
        self.invoke(FLAG, closed, "--force", code=1)
        if not os.access(closed, os.W_OK):
            self.invoke(FLAG, closed / "out", "--mfcc", old, "--force", code=1)
        self.source.write_bytes(recording(broken=True))
        args = (*self.grid, FLAG, old, "--allow-float", "--channel", 1, "--force")
        for radius in (1, 16):
            issue = self.invoke(*args, RADIUS, radius, "--mfcc", "base", "--mel", "new", code=1)
            self.assertIn(f"sample {START + 3199}", issue)
        self.invoke(*args, "--end-sample", START + 3199, "--quiet")
        self.assertEqual(len(self.rows(old.read_bytes(), 13)), 23)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
