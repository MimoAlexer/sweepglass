"""Standalone triad labels, audibility controls and simultaneous exports."""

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
NAME, FLAG, A4, GATE = "triads", "--triads", "--a4-hz", "--triad-db"
HEADER = "frame,start_sample,time_s,power,detected,root,quality,chord,coverage,margin,weakest"
IDENTITY = ("root", "quality", "chord")
SCORES = ("coverage", "margin", "weakest")
START, COUNT, RATE = 17, 3307, 8192
PEERS = ("png", "plot", "peaks", "tracks", "features", "spectrum", "psd", "pitch",
         "events", "labels", "stereo", "coherence", "channel-stats", "waveform",
         "envelope", "delay", "bands", "band-plot", "flux", "onsets", "onset-labels",
         "harmonics", "notes", "note-labels", "midi", "cues", "audio", "aligned-audio",
         "noise-profile", "band-audio", "residual-audio", "float-audio", "matrix", "complex-matrix", "npz",
         "compare", "compare-frames", "pair-audio", "difference-audio", "compare-summary",
         "error-ranges", "error-labels", "loudness", "loudness-history", "loudness-plot", "true-peaks",
         "normalized-audio", "mel", "mfcc", "mel-png", "mel-plot", "mfcc-deltas", "features-npz",
         "chroma", "chroma-png", "chroma-plot")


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


def progression():
    # 2 Hz per FFT bin. Whole-bin tones approximate C# major and B minor.
    major = (554, 698, 830)
    data = bytearray()
    for tones, gain in ((major, 5000), ((494, 588, 740), 5000),
                        ((440,), 5000), ((), 0), (major, 24)):
        for n in range(4096):
            data.extend(struct.pack("<h", round(gain * sum(math.sin(math.tau * hz * n / RATE) for hz in tones))))
    fmt = struct.pack("<4sIHHIIHH", b"fmt ", 16, 1, 1, RATE, RATE * 2, 2, 16)
    body = b"WAVE" + fmt + struct.pack("<4sI", b"data", len(data)) + data
    return b"RIFF" + struct.pack("<I", len(body)) + body


class TriadCliTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="private_triad_X24 ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "input_M47.wav"
        self.source.write_bytes(recording())
        self.path = self.root / "chord table T19.csv"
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
        self.assertEqual(data.splitlines()[0].decode(), HEADER)
        rows = list(csv.DictReader(data.decode().splitlines()))
        self.assertTrue(rows)
        for row in rows:
            self.assertIn(row["detected"], ("0", "1"))
            for key in SCORES:
                self.assertTrue(math.isfinite(float(row[key])))
            if row["detected"] == "0":
                self.assertEqual([row[key] for key in IDENTITY], ["", "", ""])
        return rows

    def test_standalone_identification_and_tuning(self):
        self.source.write_bytes(progression())
        self.grid = ("--fft", 4096, "--hop", 4096)
        self.assertIn(self.path.name.encode(), self.invoke(*self.grid, FLAG, self.path))
        self.assertEqual(set(self.root.iterdir()), {self.path, self.source})
        baseline = self.path.read_bytes()
        rows = self.read(baseline)
        self.assertEqual([r["detected"] for r in rows], ["1", "1", "0", "0", "0"])
        self.assertEqual([tuple(r[k] for k in IDENTITY) for r in rows[:2]],
                         [("C#", "major", "C#"), ("B", "minor", "Bm")])
        self.assertGreater(float(rows[2]["power"]), 0)
        for key in ("power", *SCORES):
            self.assertEqual(float(rows[3][key]), 0)
        _, paired = self.export((NAME, "chroma"), *self.grid, A4, 440, GATE, -50, "--quiet")
        self.assertEqual(paired[NAME], baseline)
        chroma = list(csv.DictReader(paired["chroma"].decode().splitlines()))
        self.assertEqual(len(chroma), len(rows))
        for triad, classes in zip(rows, chroma):
            for field in ("frame", "start_sample", "time_s", "power"):
                self.assertEqual(triad[field], classes[field])
        _, shift = self.export((NAME,), *self.grid, A4, 440 * 2 ** (1 / 12), "--quiet")
        self.assertEqual([r["chord"] for r in self.read(shift[NAME])[:2]], ["C", "A#m"])

    def test_gate_changes_decisions_but_keeps_all_scores(self):
        self.source.write_bytes(progression())
        self.grid = ("--fft", 4096, "--hop", 4096)
        all_rows = []
        for gate, chords in ((-240, ["C#", "Bm", "", "", "C#"]), (0, [""] * 5)):
            _, files = self.export((NAME,), *self.grid, GATE, gate, "--quiet")
            rows = self.read(files[NAME])
            self.assertEqual([row["chord"] for row in rows], chords)
            all_rows.append([[r[key] for key in ("power", *SCORES)] for r in rows])
        self.assertEqual(all_rows[0], all_rows[1])

    def test_read_only_plans_cropped_padded_and_dc_frames(self):
        self.assertEqual(self.plan(), self.plan(GATE, -50))
        for args in ((), ("--end-sample", START + 17), ("--max-hz", 0)):
            opts = (*args, GATE, -36.25)
            plan = self.plan(*opts)
            self.assertEqual(plan["csv"]["triad_rows"], plan["stft"]["frames"])
            self.assertEqual(plan["csv"]["triad_db"], -36.25)
            _, files = self.export((NAME,), *self.grid, *opts, "--quiet")
            rows = self.read(files[NAME])
            self.assertEqual(len(rows), plan["csv"]["triad_rows"])
            for i, row in enumerate(rows):
                self.assertEqual((int(row["frame"]), int(row["start_sample"])), (i, START + i * 128))
            if "--max-hz" in args:
                self.assertTrue(all(r["detected"] == "0" and float(r["power"]) == 0 for r in rows))

    def test_combined_export_preserves_chromagrams_notes_and_status_three(self):
        reference = self.root / "reference.wav"
        reference.write_bytes(recording())
        args = (*self.grid, "--channel", "side", "--pair", "1,2", "--summary",
                "--loudness-mode", "program", "--loudness-range", "--target-lufs", -23,
                "--noise-range", "0:256", "--reference", reference, "--reference-channel", 2,
                "--check-error", .001, "--error-gap", 2, "--embed-cues", "errors", "--mark-errors",
                "--max-width", 4, "--max-height", 12, "--columns", 16, "--fundamental-hz", 256,
                "--refine", "--phase", "--reassign", "--log-frequency", "--floor-db", -20, A4, 442, "--pitch-threshold", .65)
        first, plain = self.export(PEERS, *args, code=3)
        second, full = self.export((*PEERS, NAME), *args, GATE, -61, code=3)
        self.assertEqual(second, first)
        for name, data in plain.items():
            self.assertEqual(full[name], data, name)
        _, solo = self.export((NAME,), *self.grid, "--channel", "side", A4, 442, GATE, -61, "--quiet")
        self.assertEqual(solo[NAME], full[NAME])

    def test_missing_consumers_bad_values_and_output_protection(self):
        page = subprocess.check_output([BINARY, "--help"], text=True, timeout=10)
        self.assertIn(FLAG, page)
        self.assertIn(GATE, page)
        self.path.write_bytes(b"keep my result")
        for options in ((FLAG,), (FLAG, ""), (FLAG, "x", FLAG, "y"), (FLAG, "x", "--inspect"),
                        ("--inspect", A4, 440), ("--inspect", GATE, 0, GATE, -80),
                        (GATE, -50, "--chroma", "x"), (GATE, -50, "--chroma-plot", "x"),
                        (FLAG, "x", "--pitch-low", 200), (FLAG, "x", "--pitch-threshold", .5),
                        (FLAG, "x", A4, -1), (FLAG, "x", A4, 440, A4, 441)):
            self.invoke(*self.grid, *options, code=2)
        for value in ("", ".0001", "-240.01", "-55dB", "nan", "inf", "-1e999"):
            self.invoke(FLAG, self.path, GATE, value, "--force", code=2)
        self.invoke(FLAG, self.path, "--chroma", "new", code=1)
        self.invoke(FLAG, self.source, "--force", code=1)
        for flag in ("--chroma", "--notes", "--pitch"):
            self.invoke(FLAG, self.path, flag, "./" + self.path.name, "--force", code=1)
        self.invoke(FLAG, self.path, "--force", "--summary", "--features", "missing/f", code=1)

    def test_unselected_bad_channel_cancels_final_frame_and_peer_exports(self):
        self.source.write_bytes(recording(broken=True))
        self.path.write_bytes(b"old table")
        args = (*self.grid, "--channel", 1, "--allow-float", FLAG, self.path, "--force")
        for extra in ((), ("--chroma", "new", "--summary", "--pitch", "p")):
            msg = self.invoke(*args, *extra, code=1)
            self.assertIn(f"sample {START + 3199}", msg)
            self.assertIn("channel 2", msg)
        self.invoke(*args, "--end-sample", START + 3199, "--quiet")
        self.assertEqual(len(self.read(self.path.read_bytes())), 23)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
