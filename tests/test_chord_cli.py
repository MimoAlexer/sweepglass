"""Public chord intervals, exact label text and CLI publication behavior."""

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
OUTPUTS = ("chords", "chord-labels")
MINIMUM, GAP, A4 = "--chord-min", "--chord-gap", "--a4-hz"
HEADER = ("chord_id,chord,root,quality,first_frame,last_frame,detected_frames,start_sample,"
          "end_sample_exclusive,start_s,end_s,duration_s,mean_coverage,mean_margin,mean_weakest")
PREFIX, SIZE, PATTERN = 16, 4096, "MM_Mm_mmMmM"
START, COUNT, RATE = 17, 3307, 8192
PEERS = ("png", "plot", "peaks", "tracks", "features", "spectrum", "psd", "pitch",
         "events", "labels", "stereo", "coherence", "channel-stats", "waveform",
         "envelope", "delay", "bands", "band-plot", "flux", "onsets", "onset-labels",
         "harmonics", "notes", "note-labels", "midi", "cues", "audio", "aligned-audio",
         "noise-profile", "band-audio", "residual-audio", "float-audio", "matrix", "complex-matrix", "npz",
         "compare", "compare-frames", "pair-audio", "difference-audio", "compare-summary",
         "error-ranges", "error-labels", "loudness", "loudness-history", "loudness-plot", "true-peaks",
         "normalized-audio", "mel", "mfcc", "mel-png", "mel-plot", "mfcc-deltas", "features-npz",
         "chroma", "chroma-png", "chroma-plot", "triads")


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
    # Nonoverlapping analysis cells have exact boundaries in the source.
    # M = C# major, m = B minor, _ = silence. The final M tests EOF flush.
    blocks = {"_": bytes(2 * SIZE)}
    for name, frequencies in (("M", (554, 698, 830)), ("m", (494, 588, 740))):
        samples = [round(5000 * sum(math.sin(math.tau * f * i / RATE) for f in frequencies))
                   for i in range(SIZE)]
        blocks[name] = struct.pack(f"<{SIZE}h", *samples)
    data = bytes(2 * PREFIX) + b"".join(blocks[k] for k in PATTERN) + bytes(22)
    fmt = struct.pack("<4sIHHIIHH", b"fmt ", 16, 1, 1, RATE, 2 * RATE, 2, 16)
    body = b"WAVE" + fmt + struct.pack("<4sI", b"data", len(data)) + data
    return b"RIFF" + struct.pack("<I", len(body)) + body


class ChordCliTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="private_chord_Z12 ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "input_M47.wav"
        self.source.write_bytes(recording())
        self.path = self.root / "chord table K73.csv"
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

    def use_progression(self):
        self.source.write_bytes(progression())
        self.grid = ("--start-sample", PREFIX, "--fft", SIZE, "--hop", SIZE)

    def check_intervals(self, files, expected):
        data = files["chords"]
        self.assertEqual(data.splitlines()[0].decode(), HEADER)
        rows = list(csv.DictReader(data.decode().splitlines()))
        self.assertEqual(len(rows), len(expected))
        labels = []
        for i, (row, (chord, first, last, count)) in enumerate(zip(rows, expected), 1):
            start, end = PREFIX + first * SIZE, PREFIX + (last + 1) * SIZE
            self.assertEqual(row["chord"], chord)
            self.assertEqual(row["root"], chord.rstrip("m"))
            self.assertEqual(row["quality"], "minor" if chord.endswith("m") else "major")
            fields = ("chord_id", "first_frame", "last_frame", "detected_frames",
                      "start_sample", "end_sample_exclusive")
            self.assertEqual(tuple(int(row[k]) for k in fields), (i, first, last, count, start, end))
            for field, n in (("start_s", start), ("end_s", end), ("duration_s", end - start)):
                self.assertAlmostEqual(float(row[field]), n / RATE, places=11)
            labels.append(f"{start / RATE:.12f}\t{end / RATE:.12f}\tChord {i} ({chord})\n")
        self.assertEqual(files["chord-labels"], "".join(labels).encode("ascii"))
        return rows

    def test_standalone_defaults_and_independent_retuning(self):
        self.use_progression()
        labels = self.root / "editor marks.txt"
        for key, path in zip(OUTPUTS, (self.path, labels)):
            stdout = self.invoke(*self.grid, "--" + key, path)
            self.assertIn(path.name.encode(), stdout)
        args = (*self.grid, A4, 440, "--triad-db", -50, GAP, 0, MINIMUM, 2, "--quiet")
        _, files = self.export(OUTPUTS, *args)
        self.assertEqual(files["chords"], self.path.read_bytes())
        self.assertEqual(files["chord-labels"], labels.read_bytes())
        self.check_intervals(files, [("C#", 0, 1, 2), ("Bm", 6, 7, 2)])
        tuned = (*self.grid, A4, 440 * 2 ** (1 / 12), "--triad-db", -70, "--quiet")
        separate = {}
        for key in OUTPUTS:
            _, item = self.export((key,), *tuned)
            separate.update(item)
        self.check_intervals(separate, [("C", 0, 1, 2), ("A#m", 6, 7, 2)])

    def test_bridge_rejections_never_cross_a_different_detected_chord(self):
        self.use_progression()
        merged = [("C#", 0, 3, 3), ("Bm", 4, 7, 3)]
        all_segments = merged + [("C#", 8, 8, 1), ("Bm", 9, 9, 1), ("C#", 10, 10, 1)]
        for gap, minimum, expected in ((1, 2, merged), (65535, 2, merged), (65535, 1, all_segments),
                                       (1, 4, []), (0, 0xffffffff, [])):
            with self.subTest(gap=gap, minimum=minimum):
                opts = (GAP, gap, MINIMUM, minimum)
                plan = self.plan(*opts)
                self.assertEqual(plan["csv"]["chord_rows_upper_bound"], len(PATTERN) // minimum)
                _, files = self.export((*OUTPUTS, "triads"), *self.grid, *opts, "--quiet")
                rows = self.check_intervals(files, expected)
                frames = list(csv.DictReader(files["triads"].decode().splitlines()))
                for row in rows:
                    lo, hi = int(row["first_frame"]), int(row["last_frame"])
                    detected = [r for r in frames[lo:hi + 1] if r["detected"] == "1"]
                    self.assertEqual(len(detected), int(row["detected_frames"]))
                    for key in ("coverage", "margin", "weakest"):
                        mean = math.fsum(float(f[key]) for f in detected) / len(detected)
                        self.assertAlmostEqual(float(row["mean_" + key]), mean, places=11)
        self.assertEqual(self.plan()["csv"]["chord_rows_upper_bound"], len(PATTERN) // 2)
        _, empty = self.export(OUTPUTS, *self.grid, "--triad-db", 0, "--quiet")
        self.assertEqual(empty, {"chords": (HEADER + "\n").encode(), "chord-labels": b""})

    def test_combined_export_preserves_all_previous_outputs(self):
        reference = self.root / "reference.wav"
        reference.write_bytes(recording())
        args = (*self.grid, "--channel", "side", "--pair", "1,2", "--summary",
                "--loudness-mode", "program", "--loudness-range", "--target-lufs", -23,
                "--noise-range", "0:256", "--reference", reference, "--reference-channel", 2,
                "--check-error", .001, "--error-gap", 2, "--embed-cues", "errors", "--mark-errors",
                "--max-width", 4, "--max-height", 12, "--columns", 16, "--fundamental-hz", 256,
                "--refine", "--phase", "--reassign", "--log-frequency", "--floor-db", -20, A4, 442, "--pitch-threshold", .65, "--triad-db", -61)
        first, plain = self.export(PEERS, *args, code=3)
        second, full = self.export((*PEERS, *OUTPUTS), *args, GAP, 2, MINIMUM, 1, code=3)
        self.assertEqual(first, second)
        for name, data in plain.items():
            self.assertEqual(full[name], data, name)
        _, separate = self.export(OUTPUTS, *self.grid, "--channel", "side", A4, 442, "--triad-db", -61,
                                  GAP, 2, MINIMUM, 1, "--quiet")
        for name, data in separate.items():
            self.assertEqual(full[name], data, name)

    def test_controls_and_conflicting_paths_preserve_files(self):
        page = subprocess.check_output([BINARY, "--help"], text=True, timeout=10)
        self.path.write_bytes(b"prior chords")
        for key in ("--chords", "--chord-labels", GAP, MINIMUM):
            self.assertIn(key, page)
            self.invoke(key, code=2)
        for option in ("--chords", "--chord-labels"):
            for rest in (("",), ("a", option, "b"), ("a", "--inspect"), ("a", A4, 0),
                         ("a", "--triad-db", 1), ("a", "--note-gap", 1), ("a", "--pitch-low", 250)):
                self.invoke(option, *rest, code=2)
            self.invoke(option, self.path, "--triads", "peer", code=1)
            self.invoke(option, self.source, "--force", code=1)
            self.invoke(option, self.path, "--triads", "./" + self.path.name, "--force", code=1)
        for key, invalid in ((GAP, ("", -1, 65536, 1.5)), (MINIMUM, ("", -1, 0, 1 << 32, "2.0"))):
            self.invoke(key, 2, "--triads", "new", code=2)
            self.invoke(key, 1, key, 2, "--inspect", code=2)
            for value in invalid:
                self.invoke(key, value, "--chord-labels", self.path, "--force", code=2)
        self.invoke("--chords", "same", "--chord-labels", "./same", "--force", code=1)
        self.invoke("--chords", self.path, "--chord-labels", "missing/peer", "--force", "--summary", code=1)

    def test_malformed_final_frame_rejects_standalone_and_grouped_outputs(self):
        self.source.write_bytes(recording(broken=True))
        self.path.write_bytes(b"keep table")
        base = (*self.grid, "--allow-float", "--channel", 1, "--force")
        for options in (("--chords", self.path), ("--chord-labels", self.path),
                        ("--chords", self.path, "--chord-labels", "new", "--summary", "--triads", "table")):
            message = self.invoke(*base, *options, code=1)
            self.assertIn(f"sample {START + 3199}", message)
            self.assertIn("channel 2", message)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
