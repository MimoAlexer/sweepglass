"""CLI routing, pitch controls and export safety for grouped notes."""

import csv
import io
import json
import math
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
import wave


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
HEADER = ("note_id,note,semitone,first_frame,last_frame,voiced_frames,start_sample,"
          "end_sample_exclusive,start_s,end_s,duration_s,geometric_hz,mean_cents,mean_clarity").split(",")
RATE, SIZE = 8192, 512
TONES = (220, 220, 0, 220, 440, 440, 0, 440, 0, 220, 0)
GRID = ("--fft", SIZE, "--hop", SIZE, "--channel", 1)
LIMITS = ("--pitch-low", 120, "--pitch-high", 600, "--pitch-threshold", .8)
OUTPUTS = ("notes", "note-labels")
PEERS = ("png", "plot", "peaks", "tracks", "features", "spectrum", "psd", "pitch",
         "events", "labels", "stereo", "coherence", "channel-stats", "audio", "band-audio",
         "waveform", "envelope", "delay", "aligned-audio", "bands", "band-plot", "flux",
         "onsets", "onset-labels", "harmonics")


class NotesCliTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="sweepglass notes ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "private_melody_R57.wav"
        with wave.open(str(self.source), "wb") as audio:
            audio.setnchannels(2)
            audio.setsampwidth(2)
            audio.setframerate(RATE)
            audio.writeframes(b"".join(
                struct.pack("<hh", round(16000 * math.sin(math.tau * hz * i / RATE)), 0)
                for hz in TONES for i in range(SIZE)))

    def snapshot(self):
        return {p.name: (p.stat().st_ino, p.stat().st_mtime_ns, p.read_bytes())
                for p in self.root.iterdir()}

    def invoke(self, *args, code=0):
        before = self.snapshot() if code or "--inspect" in args else None
        p = subprocess.run(list(map(str, [BINARY, self.source, *args])), cwd=self.root,
                           capture_output=True, text=True, timeout=12)
        self.assertEqual(p.returncode, code, f"{args!r}\n{p.stderr}")
        if before is not None:
            self.assertEqual(self.snapshot(), before)
        if code or "--quiet" in args:
            self.assertEqual(p.stdout, "")
        if code:
            self.assertIn("sweepglass:", p.stderr)
            self.assertNotIn(".sweepglass-", p.stderr)
        else:
            self.assertEqual(p.stderr, "")
        return p.stdout

    def export(self, names, *args):
        with tempfile.TemporaryDirectory(dir=self.root) as folder:
            paths = {name: Path(folder) / name for name in names}
            flags = [item for name, path in paths.items() for item in ("--" + name, path)]
            self.invoke(*args, *flags, "--quiet")
            self.assertEqual(set(Path(folder).iterdir()), set(paths.values()))
            return {name: path.read_bytes() for name, path in paths.items()}

    def rows(self, data):
        reader = csv.DictReader(io.StringIO(data.decode("ascii")))
        self.assertEqual(reader.fieldnames, HEADER)
        rows = list(reader)
        self.assertTrue(all(None not in row and None not in row.values() for row in rows))
        return rows

    def check_labels(self, data):
        rows = self.rows(data["notes"])
        lines = []
        for index, row in enumerate(rows, 1):
            self.assertEqual(int(row["note_id"]), index)
            begin = int(row["start_sample"]) / RATE
            end = int(row["end_sample_exclusive"]) / RATE
            lines.append(f"{begin:.12f}\t{end:.12f}\tNote {index} ({row['note']})\n")
        self.assertEqual(data["note-labels"], "".join(lines).encode("ascii"))
        return rows

    def test_help_defaults_standalone_and_combined(self):
        help_text = subprocess.check_output([BINARY, "--help"], text=True, timeout=10)
        for flag in ("--notes", "--note-labels", "--a4-hz", "--note-gap", "--note-min"):
            self.assertIn(flag, help_text)
        standalone = {}
        for kind, summary in (("notes", "2 notes"), ("note-labels", "2 note labels")):
            target = self.root / ("separate " + kind)
            text = self.invoke(*GRID, "--" + kind, target)
            self.assertIn(summary, text)
            self.assertIn(target.name, text)
            standalone[kind] = target.read_bytes()
        explicit = self.export(OUTPUTS, *GRID, "--a4-hz", 440, "--note-gap", 0, "--note-min", 2)
        self.assertEqual(explicit, standalone)
        rows = self.check_labels(standalone)
        self.assertEqual([(r["note"], r["first_frame"], r["last_frame"]) for r in rows],
                         [("A3", "0", "1"), ("A4", "4", "5")])
        summary = self.invoke(*GRID, "--end-sample", SIZE * 2, "--notes", "a", "--note-labels", "b")
        self.assertIn("1 note ", summary)
        self.assertIn("1 note label ", summary)

    def test_gap_bridges_only_unvoiced_frames_and_minimum_counts_voices(self):
        for gap, minimum, expected in (
            (0, 1, [(0, 1, 2), (3, 3, 1), (4, 5, 2), (7, 7, 1), (9, 9, 1)]),
            (1, 3, [(0, 3, 3), (4, 7, 3)]),
            (65535, 4, []),
        ):
            with self.subTest(gap=gap, minimum=minimum):
                flags = (*GRID, *LIMITS, "--note-gap", gap, "--note-min", minimum)
                data = self.export(OUTPUTS, *flags)
                rows = self.check_labels(data)
                self.assertEqual([(int(r["first_frame"]), int(r["last_frame"]), int(r["voiced_frames"]))
                                  for r in rows], expected)
                for name in OUTPUTS:
                    self.assertEqual(self.export((name,), *flags)[name], data[name])

    def test_tuning_is_shared_with_pitch_and_does_not_change_measurements(self):
        standard = self.export(("pitch", *OUTPUTS), *GRID, *LIMITS)
        original = list(csv.DictReader(io.StringIO(standard["pitch"].decode("ascii"))))
        for reference in (220, 5e-324, 1e-308, 1e-307, 1e307):
            with self.subTest(a4=reference):
                args = (*GRID, *LIMITS, "--a4-hz", reference)
                tuned = self.export(("pitch", *OUTPUTS), *args)
                rows = self.check_labels(tuned)
                self.assertEqual(len(rows), 2)
                for name in ("pitch", *OUTPUTS):
                    self.assertEqual(self.export((name,), *args)[name], tuned[name])
                pitch = list(csv.DictReader(io.StringIO(tuned["pitch"].decode("ascii"))))
                for field in ("pitch_hz", "clarity"):
                    self.assertEqual([r[field] for r in pitch], [r[field] for r in original])
                for row in rows:
                    self.assertEqual(row["note"], pitch[int(row["first_frame"])]["note"])
                    self.assertLessEqual(abs(float(row["mean_cents"])), 50.000001)
                if reference == 220:
                    self.assertEqual([row["note"] for row in rows], ["A4", "A5"])

    def test_inspection_counts_and_control_dependencies(self):
        for minimum, gap in ((None, 0), (1, 1), (3, 0), (4294967295, 65535)):
            extra = () if minimum is None else ("--note-min", minimum, "--note-gap", gap)
            plan = json.loads(self.invoke("--inspect", *GRID, *extra))
            self.assertEqual(plan["csv"]["pitch_rows"], len(TONES))
            self.assertEqual(plan["csv"]["note_rows_upper_bound"], len(TONES) // (minimum or 2))
        for flag, value in (("--pitch-low", 120), ("--pitch-high", 600),
                            ("--pitch-threshold", .5), ("--a4-hz", 440)):
            self.invoke("--inspect", *GRID, flag, value, code=2)
        for flag, value in (("--note-gap", 0), ("--note-min", 2)):
            self.invoke(*GRID, "--pitch", "p", flag, value, code=2)
            self.invoke(*GRID, "--labels", "l", flag, value, code=2)
        self.invoke(*GRID, "--events", "e", "--a4-hz", 440, code=2)

    def test_every_prior_export_is_byte_identical(self):
        common = ("--fft", SIZE, "--hop", SIZE // 2, "--channel", 1, *LIMITS, "--a4-hz", 442)
        controls = ("--overlay-tracks", 2, "--refine", "--phase", "--log-frequency",
                    "--event-db", -40, "--mark-events", "--onset-db", -50, "--mark-onsets",
                    "--fundamental-hz", 220, "--bands-per-octave", 6, "--display-floor-db", -75,
                    "--max-width", 10, "--max-height", 20, "--lag-samples", 3)
        notes = ("--note-min", 1, "--note-gap", 1)
        baseline = self.export(PEERS, *common, *controls)
        baseline.update(self.export(OUTPUTS, *common, *notes))
        combined = self.export((*PEERS, *OUTPUTS), *common, *controls, *notes)
        for name, expected in baseline.items():
            self.assertEqual(combined[name], expected, name)
        self.assertTrue(self.check_labels(combined))

    def test_validation_and_collision_failures_preserve_prior_outputs(self):
        prior = self.root / "prior notes"
        prior.write_bytes(b"earlier result")
        for key, bad in (("--note-gap", (-1, 65536, "1.5")), ("--note-min", (0, 4294967296, "1e1")),
                         ("--a4-hz", (0, -1, "nan", "inf", "440Hz", "1e-400")),
                         ("--pitch-threshold", (-.1, 1.1)), ("--pitch-low", (31,)),
                         ("--pitch-high", (2049,))):
            for value in bad:
                with self.subTest(option=key, value=value):
                    self.invoke(*GRID, "--notes", prior, "--note-labels", "new", key, value,
                                "--force", "--quiet", code=2)
                    if key in ("--note-gap", "--note-min"):
                        self.invoke("--inspect", *GRID, key, value, code=2)
        for key, value in (("--note-gap", 2), ("--note-min", 1), ("--a4-hz", 440)):
            self.invoke("--notes", "a", key, code=2)
            self.invoke("--note-labels", "b", key, value, key, value, code=2)
        for flag in ("--notes", "--note-labels"):
            self.invoke(flag, code=2)
            self.invoke(flag, "", code=2)
            self.invoke(flag, "a", flag, "b", code=2)
            self.invoke("--inspect", flag, "a", code=2)
            self.invoke(flag, prior, "--pitch", "new", code=1)
            self.invoke(flag, self.source, "--force", "--pitch", prior, code=1)
            self.invoke(flag, "absent/out", "--force", "--events", prior, code=1)
            for peer in ("--pitch", "--events", "--labels", "--onset-labels", "--audio"):
                self.invoke("--force", flag, "same", peer, "./same", code=1)
        self.invoke("--notes", "same", "--note-labels", "./same", "--force", code=1)
        self.invoke(*GRID, "--note-min", 4, "--note-labels", prior, "--force", "--quiet")
        self.assertEqual(prior.read_bytes(), b"")


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
