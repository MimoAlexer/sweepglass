"""Black-box integration checks for whole-selection difference ranges."""

import csv
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
CSV, LABELS = "--error-ranges", "--error-labels"
LIMIT, GAP, CHECK, REPORT = "--error-limit", "--error-gap", "--check-error", "--compare-summary"
HEADER = ("range_id,start_sample,end_sample_exclusive,reference_start_sample,"
          "reference_end_sample_exclusive,start_s,end_s,span_samples,exceeded_samples,"
          "peak_sample,reference_peak_sample,difference_peak")
RATE, START, OTHER, COUNT = 8000, 21, 33, 275
MAX_GAP = (1 << 32) - 1
EDITS = {0: .125, 1: -.25, 2: .5, 5: .375, 9: -.5, 255: .25, 258: -.5, 274: .375}
PEERS = ("png", "plot", "peaks", "tracks", "features", "spectrum", "psd", "pitch",
         "events", "labels", "stereo", "coherence", "channel-stats", "waveform",
         "envelope", "delay", "bands", "band-plot", "flux", "onsets", "onset-labels",
         "harmonics", "notes", "note-labels", "midi", "cues", "audio", "aligned-audio",
         "noise-profile", "band-audio", "residual-audio", "float-audio", "matrix", "complex-matrix", "npz",
         "compare", "compare-frames", "pair-audio", "difference-audio", "compare-summary")


def recording(reference=False, broken=False):
    # Compare primary right with reference left. Unselected channels differ
    # everywhere. Edits at offsets 258 and 274 lie beyond the last full frame.
    start = OTHER if reference else START
    data = bytearray()
    for n in range(-start, COUNT + 2):
        value = (0, .125, .25, .125, 0, -.125, -.25, -.125)[n % 8]
        delta = EDITS.get(n, 0 if 0 <= n < COUNT else .5)
        side = float("nan") if broken and n == COUNT - 1 else .75
        pair = (value + delta, side) if reference else (-side, value)
        data.extend(struct.pack("<dd", *pair))
    fmt = struct.pack("<4sIHHIIHH", b"fmt ", 16, 3, 2, RATE, RATE * 16, 16, 64)
    body = b"WAVE" + fmt + struct.pack("<4sI", b"data", len(data)) + data
    return b"RIFF" + struct.pack("<I", len(body)) + body


class ErrorRangesCliTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="private ranges ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / "primary take.wav"
        self.ref = self.root / "second take.wav"
        self.source.write_bytes(recording())
        self.ref.write_bytes(recording(True))
        self.csv = self.root / "changes.csv"
        self.labels = self.root / "editor labels.txt"
        self.report = self.root / "statistics.json"
        self.settings = ("--allow-float", "--channel", 2, "--start-sample", START,
                         "--window", 128, "--fft", 256, "--hop", 64,
                         "--reference", self.ref, "--reference-channel", 1, "--reference-start", OTHER)
        self.args = (*self.settings, "--end-sample", START + COUNT)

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

    def read_ranges(self):
        with self.csv.open(encoding="utf-8", newline="") as stream:
            rows = csv.DictReader(stream)
            self.assertEqual(rows.fieldnames, HEADER.split(","))
            return list(rows)

    def test_standalone_tables_editor_labels_and_clean_replacement(self):
        args = (*self.args, GAP, 2, LIMIT, .125)
        self.assertIn(self.csv.name.encode(), self.invoke(*args, CSV, self.csv))
        self.assertFalse(self.labels.exists())
        self.invoke(*args, LABELS, self.labels, "--quiet")
        rows = self.read_ranges()
        # A two-sample quiet interval bridges the edits, three splits them.
        groups = [(1, 6, 3), (9, 10, 1), (255, 259, 2), (274, 275, 1)]
        self.assertEqual(len(rows), len(groups))
        text = []
        for index, (row, (lo, hi, count)) in enumerate(zip(rows, groups), 1):
            start, end = (START + lo) / RATE, (START + hi) / RATE
            text.append(f"{start:.12f}\t{end:.12f}\tDifference {index}\n")
            expected = (index, START + lo, START + hi, OTHER + lo, OTHER + hi, hi - lo, count)
            fields = ("range_id", "start_sample", "end_sample_exclusive", "reference_start_sample",
                      "reference_end_sample_exclusive", "span_samples", "exceeded_samples")
            self.assertEqual(tuple(int(row[field]) for field in fields), expected)
            self.assertEqual((row["start_s"], row["end_s"]), (f"{start:.12f}", f"{end:.12f}"))
        self.assertEqual(self.labels.read_bytes(), "".join(text).encode())
        paths = (CSV, self.csv, LABELS, self.labels, "--force", "--quiet")
        self.invoke(*self.args, *paths, GAP, MAX_GAP, code=0)
        merged, = self.read_ranges()
        self.assertEqual((int(merged["span_samples"]), int(merged["exceeded_samples"])), (COUNT, 8))
        self.invoke(*self.args, *paths, CHECK, .5)
        self.assertEqual(self.csv.read_bytes(), (HEADER + "\n").encode())
        self.assertEqual(self.labels.read_bytes(), b"")

    def test_read_only_inspection_bound_counts_samples_not_windows(self):
        before = self.snapshot()
        plain = json.loads(self.invoke("--allow-float", "--inspect"))
        self.assertNotIn("error_ranges_upper_bound", plain["csv"])
        for count, gap in ((COUNT, None), (COUNT, 0), (COUNT, 2), (1, 0), (2, 0),
                           (3, 0), (4, 1), (127, 126), (COUNT, MAX_GAP)):
            flags = () if gap is None else (GAP, gap)
            plan = json.loads(self.invoke(*self.settings, "--end-sample", START + count,
                                          "--inspect", *flags))
            self.assertEqual(plan["csv"]["error_ranges_upper_bound"],
                             1 + (count - 1) // ((gap or 0) + 2))
        self.assertEqual(self.snapshot(), before)

    def test_report_threshold_does_not_gate_exit_and_check_publishes_all_peers(self):
        self.invoke(*self.args, REPORT, self.report, LIMIT, .125, "--quiet")
        report = json.loads(self.report.read_bytes())
        self.assertEqual((report["error_limit"], report["exceeded_samples"]), (.125, 7))
        self.assertIs(report["within_limit"], False)
        peers = {key: self.root / key for key in PEERS}
        flags = [token for name, path in peers.items() for token in ("--" + name, path)]
        args = (*self.args, "--summary", "--fundamental-hz", 250, "--noise-range", "0:256",
                "--min-hz", 250, "--max-hz", 2000, "--max-width", 8, "--max-height", 12,
                "--phase", "--refine", "--reassign", "--overlay-tracks", 2, *flags)
        summary = self.invoke(*args, CHECK, .125, code=3)
        self.assertEqual(json.loads(summary)["channel"], "2")
        baseline = {key: path.read_bytes() for key, path in peers.items()}
        self.assertEqual(json.loads(baseline["compare-summary"]), report)
        paths = (CSV, self.csv, LABELS, self.labels, GAP, 2, "--force")
        self.assertEqual(self.invoke(*args, *paths, LIMIT, .125), summary)
        for key, path in peers.items():
            self.assertEqual(path.read_bytes(), baseline[key], key)
        baseline.update({"csv": self.csv.read_bytes(), "labels": self.labels.read_bytes()})
        peers.update({"csv": self.csv, "labels": self.labels})
        for path in peers.values():
            path.write_bytes(b"old destination")
        self.assertEqual(self.invoke(*args, *paths, CHECK, .125, code=3), summary)
        for key, path in peers.items():
            self.assertEqual(path.read_bytes(), baseline[key], key)
        self.invoke(*self.args, CSV, self.csv, CHECK, 0, "--quiet", "--force", code=3)
        self.assertEqual(sum(int(r["exceeded_samples"]) for r in self.read_ranges()), 8)
        self.invoke(*self.args, LABELS, self.labels, LIMIT, 2, "--quiet", "--force")
        self.assertEqual(self.labels.read_bytes(), b"")

    def test_options_and_dependencies(self):
        help_text = subprocess.check_output([BINARY, "--help", "compare"], text=True, timeout=10)
        for flag in (CSV, LABELS, GAP, LIMIT):
            self.assertIn(flag, help_text)
            self.invoke("--allow-float", flag, "out" if flag in (CSV, LABELS) else 1, code=2)
            self.invoke(*self.args, flag, code=2)
        for paths in ((CSV, "a"), (LABELS, "b")):
            self.invoke(*self.args, *paths, paths[0], "new", code=2)
            self.invoke(*self.args, paths[0], "", code=2)
            self.invoke(*self.args, "--inspect", *paths, code=2)
        for flags in ((GAP, 1, REPORT, "out"), (GAP, 0, CHECK, 0), (LIMIT, 1, "--inspect"),
                      (LIMIT, 0, "--compare", "peer"), (LIMIT, 0, CHECK, 0, CSV, "out"),
                      (CHECK, .5, LIMIT, .25, REPORT, "out"), (GAP, 0, GAP, 1, LABELS, "out"),
                      (LIMIT, 0, LIMIT, 0, CSV, "out")):
            with self.subTest(flags=flags):
                self.invoke(*self.args, *flags, code=2)
        for flag, values in ((GAP, ("", -1, 1.5, "3s", MAX_GAP + 1, 1 << 64)),
                             (LIMIT, ("", "-0.001", "2.0001", "nan", "inf", "1e999", "0dB"))):
            for value in values:
                self.invoke(*self.args, LABELS, "new", flag, value, code=2)
        self.invoke("--allow-float", "--inspect", GAP, 0, code=2)

    def test_protection_for_sources_existing_outputs_and_aliases(self):
        self.csv.write_bytes(b"prior comparison")
        self.labels.write_bytes(b"prior labels")
        args = (*self.args, CHECK, 0, "--summary")
        for flag, path in ((CSV, self.csv), (LABELS, self.labels)):
            self.invoke(*args, flag, path, REPORT, "new", code=1)
            for original in (self.source, self.ref):
                self.invoke(*args, flag, original, "--force", code=1)
            self.invoke(*args, flag, path, REPORT, "./" + path.name, "--force", code=1)
        self.invoke(*args, CSV, "same", LABELS, "./same", "--force", code=1)
        self.invoke(*args, CSV, self.csv, LABELS, "missing/file", "--force", code=1)
        try:
            os.link(self.ref, self.root / "alias.wav")
        except (OSError, NotImplementedError) as error:
            self.skipTest(f"hard links unavailable: {error}")
        self.invoke(*args, CSV, self.csv, LABELS, "alias.wav", "--force", code=1)

    def test_malformed_ignored_tail_wins_over_partial_ranges_and_exit_three(self):
        self.csv.write_bytes(b"old CSV")
        self.labels.write_bytes(b"old labels")
        for ref in (False, True):
            self.source.write_bytes(recording(broken=not ref))
            self.ref.write_bytes(recording(True, broken=ref))
            plan = json.loads(self.invoke(*self.args, "--inspect", GAP, 2))
            self.assertEqual(plan["stft"]["ignored_tail_samples"], 19)
            self.invoke(*self.args, "--compare-frames", "frames", "--force", "--quiet")
            for flags in ((CSV, self.csv), (LABELS, self.labels),
                          (CSV, self.csv, LABELS, self.labels, CHECK, 0, REPORT, self.report,
                           "--summary", "--png", "new.png")):
                msg = self.invoke(*self.args, *flags, "--force", code=1)
                self.assertIn(f"sample {(OTHER if ref else START) + COUNT - 1}", msg)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
