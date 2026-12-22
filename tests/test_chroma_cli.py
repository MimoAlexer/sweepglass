"""Tuning, timing and coexistence of the chroma CSV with other CLI outputs."""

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
NAME, FLAG, A4 = "chroma", "--chroma", "--a4-hz"
NOTES = "C C# D D# E F F# G G# A A# B".split()
FIELDS = [note.replace("#", "_sharp") for note in NOTES]
HEADER = ["frame", "start_sample", "time_s", "power", "dominant", "share", *FIELDS]
START, COUNT, RATE = 17, 3307, 8192
PEERS = ("png", "plot", "peaks", "tracks", "features", "spectrum", "psd", "pitch",
         "events", "labels", "stereo", "coherence", "channel-stats", "waveform",
         "envelope", "delay", "bands", "band-plot", "flux", "onsets", "onset-labels",
         "harmonics", "notes", "note-labels", "midi", "cues", "audio", "aligned-audio",
         "noise-profile", "band-audio", "residual-audio", "float-audio", "matrix", "complex-matrix", "npz",
         "compare", "compare-frames", "pair-audio", "difference-audio", "compare-summary",
         "error-ranges", "error-labels", "loudness", "loudness-history", "loudness-plot", "true-peaks",
         "normalized-audio", "mel", "mfcc", "mel-png", "mel-plot", "mfcc-deltas", "features-npz")


def recording(broken=False):
    tag, stride, bits = (3, 8, 32) if broken else (1, 4, 16)
    fmt = struct.pack("<HHIIHH", tag, 2, RATE, RATE * stride, stride, bits)
    data = bytearray()
    for i in range(-START, COUNT):
        left = (0, 4096, 8192, 4096, 0, -4096, -8192, -4096)[i % 8]
        left += (i * 73 % 301) - 150
        left //= (1, 8, 2, 4, 1, 3)[(i // 256) % 6]
        # Nonzero DC on the left. The right is silent unless checking a late failure.
        left += 1536
        if broken:
            right = float("nan") if i == 3199 else 0
            data.extend(struct.pack("<ff", left / 32768, right))
        else:
            data.extend(struct.pack("<hh", left, 0))
    body = b"WAVEfmt " + struct.pack("<I", len(fmt)) + fmt + struct.pack("<4sI", b"data", len(data)) + data
    return b"RIFF" + struct.pack("<I", len(body)) + body


class ChromaCliTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="private_chroma_R08 ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "input_M47.wav"
        self.source.write_bytes(recording())
        self.path = self.root / "pitch classes P18.csv"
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

    def read(self, data):
        table = csv.DictReader(data.decode("utf-8").splitlines())
        self.assertEqual(table.fieldnames, HEADER)
        result = list(table)
        self.assertTrue(result)
        return result

    def standalone(self, *args):
        _, files = self.export((NAME,), *self.grid, *args, "--quiet")
        return self.read(files[NAME])

    def test_default_export_matches_frame_times_and_selected_non_dc_power(self):
        selection = ("--channel", 1, "--min-hz", 128, "--max-hz", 2048)
        self.assertIn(self.path.name.encode(), self.invoke(*self.grid, *selection, FLAG, self.path))
        plan = self.plan(*selection)
        self.assertEqual(plan["csv"]["chroma_rows"], plan["stft"]["frames"])
        _, pair = self.export((NAME, "features"), *self.grid, *selection, A4, 440, "--quiet")
        self.assertEqual(self.path.read_bytes(), pair[NAME])
        rows = self.read(pair[NAME])
        frames = list(csv.DictReader(pair["features"].decode().splitlines()))
        self.assertEqual(len(rows), plan["csv"]["chroma_rows"])
        self.assertEqual(len(rows), len(frames))
        for row, reference in zip(rows, frames):
            for field in HEADER[:3]:
                self.assertEqual(row[field], reference[field])
            values = [float(row[k]) for k in FIELDS]
            total = float(row["power"])
            self.assertTrue(all(math.isfinite(v) and v >= 0 for v in values))
            self.assertGreater(total, 0)
            self.assertAlmostEqual(total, math.fsum(values), places=12)
            self.assertAlmostEqual(total, float(reference["band_power"]), places=12)
            self.assertEqual(row["dominant"], NOTES[values.index(max(values))])
            self.assertAlmostEqual(float(row["share"]), max(values) / total, places=11)

    def test_a4_changes_class_assignment_without_changing_bin_energy(self):
        # Exactly one positive FFT bin. A4=512 Hz puts 1,024 Hz on A5.
        # Move the same bin to a quarter semitone above C sharp.
        only = ("--channel", 1, "--min-hz", 1024, "--max-hz", 1024)
        a = self.standalone(*only, A4, 512)
        sharp = self.standalone(*only, A4, 1024 * 2 ** (-4.25 / 12))
        self.assertEqual(len(a), len(sharp))
        for first, second in zip(a, sharp):
            self.assertEqual(first["dominant"], "A")
            self.assertEqual(second["dominant"], "C#")
            self.assertAlmostEqual(float(first["share"]), 1, places=11)
            self.assertAlmostEqual(float(second["share"]), .75, places=11)
            power = float(first["power"])
            self.assertGreater(power, 0)
            self.assertAlmostEqual(power, float(second["power"]), places=13)
            self.assertAlmostEqual(float(second["C_sharp"]), .75 * power, places=12)
            self.assertAlmostEqual(float(second["D"]), .25 * power, places=12)

    def test_silence_and_nonzero_dc_have_no_class_or_share(self):
        dc = ("--channel", 1, "--max-hz", 0)
        _, data = self.export((NAME, "features"), *self.grid, *dc, "--quiet")
        loud = list(csv.DictReader(data["features"].decode().splitlines()))
        self.assertTrue(all(float(row["band_power"]) > 0 for row in loud))
        for args in (dc, ("--channel", 2), ("--channel", 2, "--end-sample", START + 17)):
            plan = self.plan(*args)
            rows = self.standalone(*args)
            self.assertEqual(len(rows), plan["csv"]["chroma_rows"])
            self.assertEqual(len(rows), plan["stft"]["frames"])
            for row in rows:
                self.assertEqual((row["dominant"], row["share"]), ("", ""))
                self.assertEqual(float(row["power"]), 0)
                self.assertTrue(all(float(row[key]) == 0 for key in FIELDS))

    def test_status_three_preserves_pitch_notes_and_all_other_existing_exports(self):
        reference = self.root / "reference.wav"
        reference.write_bytes(recording())
        args = (*self.grid, "--channel", "side", "--pair", "1,2", "--summary",
                "--loudness-mode", "program", "--loudness-range", "--target-lufs", -23,
                "--noise-range", "0:256", "--reference", reference, "--reference-channel", 2,
                "--check-error", .001, "--error-gap", 2, "--embed-cues", "errors", "--mark-errors",
                "--max-width", 4, "--max-height", 8, "--columns", 16, "--fundamental-hz", 256,
                "--refine", "--phase", "--reassign", "--log-frequency", "--floor-db", -20, A4, 442, "--pitch-threshold", .65)
        first, plain = self.export(PEERS, *args, code=3)
        second, combined = self.export((*PEERS, NAME), *args, code=3)
        self.assertEqual(first, second)
        for name, data in plain.items():
            self.assertEqual(combined[name], data, name)
        _, solo = self.export((NAME,), *self.grid, "--channel", "side", A4, 442, "--quiet")
        self.assertEqual(combined[NAME], solo[NAME])

    def test_tuning_dependencies_and_file_protection(self):
        page = subprocess.check_output([BINARY, "--help"], text=True, timeout=10)
        self.assertIn(FLAG, page)
        self.assertIn(A4, page)
        self.path.write_bytes(b"old result")
        for flags in ((FLAG,), (FLAG, ""), (FLAG, "out", FLAG, "second"), (FLAG, "out", "--inspect"),
                      ("--inspect", A4, 440), ("--features", "new", A4, 442),
                      (FLAG, "out", A4, 440, A4, 442), (FLAG, "out", "--note-gap", 1),
                      (FLAG, "out", "--pitch-low", 250), (FLAG, "out", "--pitch-high", 1500),
                      (FLAG, "out", "--pitch-threshold", .8)):
            with self.subTest(flags=flags):
                self.invoke(*self.grid, *flags, code=2)
        for bad in ("", 0, -1, "nan", "inf", "440Hz", "1e999"):
            self.invoke(FLAG, self.path, "--force", A4, bad, code=2)
        self.invoke(FLAG, self.path, "--notes", "new", code=1)
        self.invoke(FLAG, self.source, "--force", code=1)
        self.invoke(FLAG, self.path, "--pitch", "./" + self.path.name, "--force", code=1)
        self.invoke(FLAG, self.path, "--summary", "--features", "missing/peer", "--force", code=1)

    def test_unselected_channel_failure_in_last_complete_frame_is_atomic(self):
        self.source.write_bytes(recording(broken=True))
        self.path.write_bytes(b"old chroma")
        args = (*self.grid, "--allow-float", "--channel", 1, FLAG, self.path, "--force")
        for extra in ((), ("--pitch", "new", "--summary", "--mel", "mel")):
            msg = self.invoke(*args, *extra, code=1)
            self.assertIn(f"sample {START + 3199}", msg)
            self.assertIn("channel 2", msg)
        self.invoke(*args, "--end-sample", START + 3199, "--quiet")
        self.assertEqual(len(self.read(self.path.read_bytes())), 23)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
