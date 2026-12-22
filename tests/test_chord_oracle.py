"""Build expected chord intervals from an independent triad CSV."""

import csv
import io
import math
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

if __package__:
    from .test_loudness_oracle import wav
else:
    from test_loudness_oracle import wav


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
RATE, WINDOW, START = 8192, 2048, 137
NAMES = "C C# D D# E F F# G G# A A# B".split()
HEADER = ("chord_id,chord,root,quality,first_frame,last_frame,detected_frames,"
          "start_sample,end_sample_exclusive,start_s,end_s,duration_s,"
          "mean_coverage,mean_margin,mean_weakest").split(",")


def stamp(sample):
    ticks = (sample * 10**12 + RATE//2) // RATE
    return f"{ticks // 10**12}.{ticks % 10**12:012d}"


def progression(symbols, hop, a4):
    # Keep the overlapped margins zero, so a rejected frame between
    # chords can be either silent or a clean isolated non-chord tone.
    overlap = WINDOW - hop
    signal = [0.] * (WINDOW + hop * (len(symbols)-1))
    for i, symbol in enumerate(symbols):
        if not symbol:
            continue
        if symbol == ".":
            keys = [69]
        else:
            root = 60 + NAMES.index(symbol.strip("~m"))
            intervals = (0, 3 if symbol.endswith("m") else 4, 7)
            keys = [root + k + 12*(voice < i%3) for voice, k in enumerate(intervals)]
        scale = .00011 if symbol.startswith("~") else .21
        for j, key in enumerate(keys):
            gain = scale * (.83 + .09 * ((i+j) % 5))
            freq = a4 * 2**((key-69)/12)
            for t in range(overlap, WINDOW-overlap):
                signal[i*hop+t] += gain * math.cos(math.tau*freq*t/RATE + .17*i + .41*j)
    return signal


def accepted_groups(rows, gap, minimum):
    hits = [i for i, r in enumerate(rows) if r["detected"] == "1"]
    cuts = [0]
    for j, (a, b) in enumerate(zip(hits, hits[1:]), 1):
        if b - a - 1 > gap or rows[a]["chord"] != rows[b]["chord"]:
            cuts.append(j)
    cuts.append(len(hits))
    return [hits[a:b] for a, b in zip(cuts, cuts[1:]) if b - a >= minimum]


class ChordTests(unittest.TestCase):
    def check(self, symbols, *, gap=None, minimum=None, hop=2041, tail=93,
              tuning=440., a4=None, threshold=None, trim=0):
        temp = tempfile.TemporaryDirectory(prefix="sweepglass chords ")
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        selected = progression(symbols, hop, tuning)
        if trim:
            selected = selected[:-trim]
        selected += [.75] * tail
        end = START + len(selected)
        signal = [-.875] * START + selected + [.875] * 143
        source = root / "chord.wav"
        source.write_bytes(wav([signal, [-v for v in signal]], RATE, True))
        args = [BINARY, source, "--quiet", "--allow-float", "--channel", "side",
                "--start-sample", START, "--end-sample", end,
                "--window", WINDOW, "--fft", WINDOW, "--hop", hop]
        for key, value in (("--a4-hz", a4), ("--triad-db", threshold)):
            if value is not None:
                args += [key, value]
        controls = []
        if gap is not None:
            controls += ["--chord-gap", gap]
        if minimum is not None:
            controls += ["--chord-min", minimum]

        def run(*opts):
            cmd = list(map(str, [*args, *opts]))
            proc = subprocess.run(cmd, cwd=root, capture_output=True, timeout=20)
            self.assertEqual(proc.returncode, 0, f"{cmd!r}\n{proc.stderr!r}")

        run("--triads", "triads.csv")
        run(*controls, "--chords", "chords.csv")
        run(*controls, "--chord-labels", "labels.txt")
        run("--triads", "joint-triads.csv", "--chords", "joint-chords.csv",
            "--chord-labels", "joint-labels.txt", "--chord-min", minimum or 2,
            "--chord-gap", gap or 0)
        for name in ("triads.csv", "chords.csv", "labels.txt"):
            self.assertEqual((root / name).read_bytes(), (root / ("joint-" + name)).read_bytes())

        with (root / "triads.csv").open(encoding="ascii", newline="") as f:
            triads = list(csv.DictReader(f))
        self.assertEqual(len(triads), len(symbols))
        reader = csv.DictReader(io.StringIO((root / "chords.csv").read_text(encoding="ascii")))
        self.assertEqual(reader.fieldnames, HEADER)
        rows = list(reader)
        groups = accepted_groups(triads, gap or 0, minimum or 2)
        self.assertEqual(len(rows), len(groups))
        centers = [START + i*hop + WINDOW//2 for i in range(len(triads))]
        boundaries = [START] + [(x+y+1)//2 for x, y in zip(centers, centers[1:])]
        boundaries.append(min(end, centers[-1] + WINDOW//2))
        labels = []
        for number, (group, row) in enumerate(zip(groups, rows), 1):
            first, last = group[0], group[-1]
            a, b = boundaries[first], boundaries[last+1]
            for field in ("chord", "root", "quality"):
                self.assertEqual(row[field], triads[first][field])
            keys = ("chord_id", "first_frame", "last_frame", "detected_frames",
                    "start_sample", "end_sample_exclusive")
            self.assertEqual(tuple(int(row[k]) for k in keys), (number, first, last, len(group), a, b))
            for name, count in (("start_s", a), ("end_s", b), ("duration_s", b-a)):
                self.assertAlmostEqual(float(row[name]), count/RATE, delta=1e-11, msg=name)
            for name in ("coverage", "margin", "weakest"):
                mean = math.fsum(float(triads[t][name]) for t in group) / len(group)
                self.assertAlmostEqual(float(row["mean_" + name]), mean, delta=1e-12, msg=name)
            labels.append(f"{stamp(a)}\t{stamp(b)}\tChord {number} ({row['chord']})\n")
        self.assertEqual((root / "labels.txt").read_bytes(), "".join(labels).encode("ascii"))
        return [(r["chord"], int(r["first_frame"]), int(r["last_frame"]),
                 int(r["detected_frames"])) for r in rows]

    def test_progression_rejected_gaps_and_filtered_interruption(self):
        symbols = ["C#", "C#", None, "C#", "C#", "F#m", "C#", "C#", ".", None,
                   "C#", "C#", "G#", "G#", "G#", None, "F#m", "F#m", "F#m"]
        self.assertEqual(self.check(symbols),
                         [("C#", 0, 1, 2), ("C#", 3, 4, 2), ("C#", 6, 7, 2),
                          ("C#", 10, 11, 2), ("G#", 12, 14, 3), ("F#m", 16, 18, 3)])
        self.assertEqual(self.check(symbols, gap=2, minimum=3),
                         [("C#", 0, 4, 4), ("C#", 6, 11, 4),
                          ("G#", 12, 14, 3), ("F#m", 16, 18, 3)])
        self.assertEqual(self.check(symbols, gap=65535, minimum=1, hop=WINDOW),
                         [("C#", 0, 4, 4), ("F#m", 5, 5, 1), ("C#", 6, 11, 4),
                          ("G#", 12, 14, 3), ("F#m", 16, 18, 3)])

    def test_gap_width_and_minimum_count_are_independent(self):
        symbols = ["Dm", None, ".", "Dm", None, None, "Am", None, "Am", "Am", None]
        self.assertEqual(self.check(symbols, gap=2, minimum=3), [("Am", 6, 9, 3)])
        self.assertEqual(self.check(symbols, gap=1), [("Am", 6, 9, 3)])
        self.assertEqual(self.check(symbols, gap=2, minimum=4294967295), [])

    def test_tuning_and_threshold_select_the_same_upstream_frames(self):
        symbols = ["Bm", "Bm", "~Bm", "Bm", "G#", ".", "G#"]
        self.assertEqual(self.check(symbols, tuning=432., a4=432.),
                         [("Bm", 0, 1, 2)])
        self.assertEqual(self.check(symbols, tuning=432., a4=432.*2**(1/12),
                                    threshold=-100, gap=1),
                         [("A#m", 0, 3, 4), ("G", 4, 6, 2)])

    def test_silence_and_padded_singleton_at_selection_end(self):
        self.assertEqual(self.check([None] * 4), [])
        self.assertEqual(self.check(["F#m"], trim=497, tail=0), [])
        self.assertEqual(self.check(["F#m"], trim=497, tail=0, minimum=1),
                         [("F#m", 0, 0, 1)])


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
