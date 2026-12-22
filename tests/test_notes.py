"""Verify note segmentation, tuning and sample-grid labels from the public pitch CSV."""

import csv
from decimal import Decimal, ROUND_HALF_UP
import math
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
import wave


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
PITCH = "frame,start_sample,time_s,pitch_hz,clarity,note,cents".split(",")
NOTES = ("note_id,note,semitone,first_frame,last_frame,voiced_frames,start_sample,"
         "end_sample_exclusive,start_s,end_s,duration_s,geometric_hz,mean_cents,mean_clarity").split(",")
NAMES = "C C# D D# E F F# G G# A A# B".split()


def name(key):
    return NAMES[key % 12] + str(key // 12 - 1)


def stamp(i, rate):
    seconds = Decimal(i) / Decimal(rate)
    return format(seconds.quantize(Decimal("0.000000000001"), rounding=ROUND_HALF_UP), "f")


def melody(keys, m=512, rate=8192, a4=440, offsets=None, overlap=0):
    """Each item supplies one frame. Shared samples are silent for exact gaps."""
    x = []
    for i, key in enumerate(keys):
        cents = offsets[i] if offsets else 0
        hz = 0 if key is None else a4 * 2**((key - 69 + cents / 100) / 12)
        x.extend([0] * overlap)
        x.extend(round(18000 * math.sin(math.tau * hz * j / rate + i * 0.37)) if hz else 0
                 for j in range(m - 2 * overlap))
    return x + [0] * overlap


def segments(pitch, a4, gap, minimum):
    """Form connected runs of voiced frames, filtering only after all breaks."""
    groups = []
    for frame, row in enumerate(pitch):
        if not row["pitch_hz"]:
            continue
        hz = float(row["pitch_hz"])
        position = 69 + 12 * math.log2(hz / a4)
        key = math.floor(position + 0.5)
        if not groups or groups[-1][-1][1] != key or frame - groups[-1][-1][0] > gap + 1:
            groups.append([])
        groups[-1].append((frame, key, hz, 100 * (position - key), float(row["clarity"])))
    return [g for g in groups if len(g) >= minimum]


class NoteTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="sweepglass notes ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / "melody.wav"
        self.pitch = self.root / "pitch.csv"
        self.notes = self.root / "notes.csv"
        self.labels = self.root / "editor.txt"

    def run_cli(self, *options):
        cmd = [BINARY, self.source, "--force", "--quiet", *self.settings, *options]
        result = subprocess.run(list(map(str, cmd)), cwd=self.root, timeout=20, capture_output=True)
        self.assertEqual(result.returncode, 0, f"{result.args!r}\n{result.stderr!r}")

    def table(self, path, header):
        with path.open(encoding="ascii", newline="") as file:
            reader = csv.DictReader(file)
            self.assertEqual(reader.fieldnames, header)
            return list(reader)

    def check(self, samples, *, m=512, hop=None, rate=8192, a4=None, gap=None, minimum=None,
              start=0, end=None, options=()):
        hop = m if hop is None else hop
        end = len(samples) if end is None else end
        with wave.open(str(self.source), "wb") as file:
            file.setparams((1, 2, rate, len(samples), "NONE", "not compressed"))
            file.writeframes(struct.pack(f"<{len(samples)}h", *samples))
        self.settings = ("--window", m, "--fft", 2 * m, "--hop", hop,
                         "--start-sample", start, "--end-sample", end, *options)
        tune = () if a4 is None else ("--a4-hz", a4)
        controls = []
        if gap is not None:
            controls += ["--note-gap", gap]
        if minimum is not None:
            controls += ["--note-min", minimum]
        self.run_cli("--pitch", self.pitch)
        ordinary = self.table(self.pitch, PITCH)
        self.run_cli(*tune, "--pitch", self.pitch)
        pitch = self.table(self.pitch, PITCH)
        self.assertEqual(len(pitch), 1 + max(0, (end - start - m) // hop))
        self.assertEqual(len(pitch), len(ordinary))
        tuning = 440 if a4 is None else a4
        for i, (old, row) in enumerate(zip(ordinary, pitch)):
            self.assertEqual([old[k] for k in PITCH[:5]], [row[k] for k in PITCH[:5]])
            self.assertEqual(int(row["frame"]), i)
            if row["pitch_hz"]:
                semitones = 69 + 12 * math.log2(float(row["pitch_hz"]) / tuning)
                nearest = math.floor(semitones + .5)
                self.assertEqual(row["note"], name(nearest))
                self.assertAlmostEqual(float(row["cents"]), 100 * (semitones - nearest), delta=1e-8)
            else:
                self.assertEqual((row["note"], row["cents"]), ("", ""))

        self.run_cli(*tune, *controls, "--notes", self.notes)
        actual = self.table(self.notes, NOTES)
        self.run_cli(*tune, *controls, "--note-labels", self.labels)
        text = self.labels.read_bytes()
        self.run_cli(*tune, *controls, "--notes", self.notes, "--note-labels", self.labels,
                     "--pitch", self.pitch)
        self.assertEqual(self.table(self.pitch, PITCH), pitch)
        self.assertEqual(self.table(self.notes, NOTES), actual)
        self.assertEqual(self.labels.read_bytes(), text)
        expected = segments(pitch, tuning, 0 if gap is None else gap, 2 if minimum is None else minimum)
        self.assertEqual(len(actual), len(expected))
        centers = [start + i * hop + m // 2 for i in range(len(pitch))]
        boundaries = [start] + [(a + b + 1) // 2 for a, b in zip(centers, centers[1:])]
        boundaries.append(min(end, centers[-1] + m // 2))
        labels = []
        for number, (row, group) in enumerate(zip(actual, expected), 1):
            frames, keys, hz, cents, clarity = zip(*group)
            first, last = frames[0], frames[-1]
            a, b = boundaries[first], boundaries[last + 1]
            key = keys[0]
            self.assertEqual(row["note"], name(key))
            self.assertEqual(tuple(int(row[k]) for k in [NOTES[0]] + NOTES[2:8]),
                             (number, key, first, last, len(group), a, b))
            values = (a / rate, b / rate, (b - a) / rate,
                      2**(math.fsum(map(math.log2, hz)) / len(hz)),
                      math.fsum(cents) / len(cents), math.fsum(clarity) / len(clarity))
            for field, value in zip(NOTES[8:], values):
                self.assertAlmostEqual(float(row[field]), value, delta=1e-8, msg=field)
            labels.append(f"{stamp(a, rate)}\t{stamp(b, rate)}\tNote {number} ({name(key)})\n")
        self.assertEqual(text, "".join(labels).encode("ascii"))
        return actual, pitch

    def test_bridging_and_minimum_count_after_note_changes(self):
        keys = [57, 57, None, 57, 57, 61, 57, 57, None, None, 57, 57, 57, None]
        for gap, minimum, expected in (
            (None, None, [(0, 1, 2), (3, 4, 2), (6, 7, 2), (10, 12, 3)]),
            (1, 2, [(0, 4, 4), (6, 7, 2), (10, 12, 3)]),
            (2, 4, [(0, 4, 4), (6, 12, 5)]),
            (2, 5, [(6, 12, 5)]),
        ):
            with self.subTest(gap=gap, minimum=minimum):
                rows, _ = self.check(melody(keys), gap=gap, minimum=minimum)
                self.assertEqual([(int(r["first_frame"]), int(r["last_frame"]),
                                   int(r["voiced_frames"])) for r in rows], expected)
                self.assertTrue(all(r["note"] == "A3" for r in rows))

    def test_custom_tuning_and_statistics_within_semitones(self):
        keys = [57, 57, None, 57, 57, 61, 61, 61, 69, 69, 69]
        offsets = [-38, -14, 0, 12, 42, -41, 5, 33, 3, 17, 41]
        x = melody(keys, m=1024, a4=432, offsets=offsets)
        rows, pitch = self.check(x, m=1024, a4=432, gap=1)
        self.assertEqual([r["note"] for r in rows], ["A3", "C#4", "A4"])
        for row, indices in zip(rows, [(0, 1, 3, 4), (5, 6, 7), (8, 9, 10)]):
            true_cents = math.fsum(offsets[i] for i in indices) / len(indices)
            self.assertAlmostEqual(float(row["mean_cents"]), true_cents, delta=1)
        arithmetic = math.fsum(float(pitch[i]["pitch_hz"]) for i in (0, 1, 3, 4)) / 4
        self.assertGreater(arithmetic - float(rows[0]["geometric_hz"]), 0.01)

    def test_same_recording_retuned_across_octaves(self):
        x = melody([69, 69, 69])
        for a4, key in [(440, 69), (220, 81), (880, 57), (56320, -15),
                        (0.859375, 177), (415.30469758, 70)]:
            with self.subTest(a4=a4):
                rows, _ = self.check(x, a4=a4)
                self.assertEqual([(int(r["semitone"]), r["note"]) for r in rows],
                                 [(key, name(key))])
                self.assertAlmostEqual(float(rows[0]["geometric_hz"]), 440, delta=0.5)

    def test_cropped_odd_hop_midpoints_and_half_up_labels(self):
        body = melody([57, 57, None, None, 61, 61, 61, None, 69, 69], overlap=3)
        x = [32767] * 5 + body + [-32768] * 157
        rows, _ = self.check(x, hop=509, start=5, end=5 + len(body) + 57)
        self.assertEqual([(int(r["start_sample"]), int(r["end_sample_exclusive"]))
                          for r in rows], [(5, 1025), (2043, 3570), (4079, 5098)])
        self.assertEqual(self.labels.read_bytes().splitlines()[0],
                         b"0.000610351563\t0.125122070313\tNote 1 (A3)")

    def test_pitch_controls_without_pitch_export_at_44100(self):
        keys = [45, 45, 57, 57, None, 69, 69, 76, 76]
        x = melody(keys, m=2048, rate=44100)
        rows, _ = self.check(x, m=2048, rate=44100,
                             options=("--pitch-low", 180, "--pitch-high", 500,
                                      "--pitch-threshold", 0.9))
        self.assertEqual([r["note"] for r in rows], ["A3", "A4"])

    def test_silence_partial_complete_and_unused_tail(self):
        self.assertEqual(self.check([0] * 1600, hop=255, minimum=1, gap=5)[0], [])
        x = [round(18000 * math.sin(math.tau * 440 * j / 8192)) for j in range(1450)]
        for length, minimum, count in [(1, 1, 0), (511, 1, 0), (512, None, 0),
                                       (512, 1, 1), (766, 1, 1), (767, None, 1)]:
            with self.subTest(length=length, minimum=minimum):
                rows, _ = self.check(x, hop=255, start=7, end=7 + length, minimum=minimum)
                self.assertEqual(len(rows), count)
                if rows:
                    self.assertEqual(int(rows[0]["end_sample_exclusive"]),
                                     7 + (767 if length == 767 else 512))


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
