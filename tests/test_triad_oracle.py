"""Score all major/minor templates against independently exported chroma."""

import csv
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
RATE, SIZE, START = 4096, 1024, 79
PITCHES = "C C# D D# E F F# G G# A A# B".split()
FIELDS = ("frame,start_sample,time_s,power,detected,root,quality,chord,"
          "coverage,margin,weakest").split(",")


def tones(keys, weights, a4=440.):
    # Use different starting phases and square-root amplitudes so weights
    # specify intended energy proportions rather than amplitudes.
    result = [0.] * SIZE
    for i, (key, weight) in enumerate(zip(keys, weights)):
        omega = math.tau * a4 * 2**((key-69)/12) / RATE
        for t in range(SIZE):
            result[t] += .32 * math.sqrt(weight) * math.cos(t*omega + .37*i)
    return result


def score(row, floor):
    power = float(row["power"])
    if not power:
        return False, "", "", "", 0., 0., [0.]
    fractions = [float(row[p.replace("#", "_sharp")]) / power for p in PITCHES]
    matches = []
    for i, name in enumerate(PITCHES):
        for third, quality, suffix in ((3, "minor", "m"), (4, "major", "")):
            shares = [fractions[(i+k) % 12] for k in (0, third, 7)]
            matches.append((math.fsum(shares), min(shares), name, quality, name+suffix))
    matches.sort(key=lambda m: m[0], reverse=True)
    coverage, minimum, note, quality, chord = matches[0]
    margin = coverage - matches[1][0]
    accepted = (10*math.log10(power) >= floor and coverage >= .70 and
                margin >= .08 and minimum >= .10)
    if not accepted:
        note = quality = chord = ""
    # A near-tied rejected winner can have a different weakest member
    # after CSV conversion and summation. Allow either numerical tie.
    candidates = [m[1] for m in matches if coverage-m[0] <= 1e-13]
    return accepted, note, quality, chord, coverage, margin, candidates


class TriadTests(unittest.TestCase):
    def check(self, x, *, a4=None, floor=None, hop=SIZE, fft=SIZE, crop=False):
        temp = tempfile.TemporaryDirectory(prefix="sweepglass triads ")
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        source = root / "sequence.wav"
        values = [.75] * START + x + [-.875] * 47
        source.write_bytes(wav([values, [-y for y in values]], RATE, True))
        args = [BINARY, source, "--quiet", "--allow-float", "--channel", "side",
                "--start-sample", START, "--end-sample", START+len(x),
                "--fft", fft, "--window", SIZE, "--hop", hop]
        if a4 is not None:
            args.extend(["--a4-hz", a4])
        if crop:
            args.extend(["--min-hz", 220, "--max-hz", 1490])

        def run(*flags):
            cmd = list(map(str, [*args, *flags]))
            proc = subprocess.run(cmd, cwd=root, capture_output=True, timeout=15)
            self.assertEqual(proc.returncode, 0, f"{cmd!r}\n{proc.stderr!r}")

        threshold = -50 if floor is None else floor
        controls = [] if floor is None else ["--triad-db", threshold]
        run("--chroma", "reference.csv")
        run("--triads", "alone.csv", *controls)
        run("--triads", "joint.csv", "--chroma", "joint-chroma.csv",
            "--triad-db", threshold, "--floor-db", -1)
        self.assertEqual((root / "reference.csv").read_bytes(), (root / "joint-chroma.csv").read_bytes())
        self.assertEqual((root / "alone.csv").read_bytes(), (root / "joint.csv").read_bytes())
        with (root / "reference.csv").open(encoding="ascii", newline="") as f:
            chroma = list(csv.DictReader(f))
        with (root / "alone.csv").open(encoding="ascii", newline="") as f:
            reader = csv.DictReader(f)
            self.assertEqual(reader.fieldnames, FIELDS)
            rows = list(reader)
        frames = 1 + max(0, len(x)-SIZE) // hop
        self.assertEqual((len(rows), len(chroma)), (frames, frames))
        for i, (actual, reference) in enumerate(zip(rows, chroma)):
            self.assertEqual(actual["frame"], str(i))
            self.assertEqual(int(actual["start_sample"]), START+i*hop)
            self.assertAlmostEqual(float(actual["time_s"]), (START+i*hop+SIZE/2)/RATE, delta=1e-11)
            for key in ("frame", "start_sample", "time_s", "power"):
                self.assertEqual(actual[key], reference[key])
            ok, root_note, quality, chord, coverage, margin, weakest = score(reference, threshold)
            self.assertEqual((actual["detected"], actual["root"], actual["quality"], actual["chord"]),
                             (str(int(ok)), root_note, quality, chord), i)
            self.assertAlmostEqual(float(actual["coverage"]), coverage, delta=2e-12)
            self.assertAlmostEqual(float(actual["margin"]), margin, delta=2e-12)
            self.assertLessEqual(min(abs(float(actual["weakest"])-v) for v in weakest), 2e-12)
        return rows

    def test_every_transposition_root_position_and_two_inversions(self):
        x, labels = [], []
        for i, name in enumerate(PITCHES):
            for third, suffix in ((4, ""), (3, "m")):
                for inversion in range(3):
                    keys = [60+i+k+12*(j < inversion) for j, k in enumerate((0, third, 7))]
                    x.extend(tones(keys, [.30, .44, .26]))
                    labels.append(name+suffix)
        self.assertEqual([r["chord"] for r in self.check(x)], labels)

    def test_each_rejection_rule_and_an_incomplete_chord(self):
        diffuse = tones([72, 76, 79, 74, 78, 82], [.24, .22, .18, .13, .12, .11])
        ambiguous = tones([72, 76, 79, 81], [.30, .28, .22, .20])
        weak = tones([72, 76, 79], [.53, .37, .10])
        dyad = tones([72, 76], [.6, .4])
        rows = self.check(diffuse + ambiguous + weak + dyad + [0.] * SIZE)
        self.assertEqual([row["detected"] for row in rows], ["0"] * 5)
        for j, row in enumerate(rows[:3]):
            passing = (float(row["coverage"]) >= .70, float(row["margin"]) >= .08,
                       float(row["weakest"]) >= .10)
            self.assertEqual(passing, tuple(i != j for i in range(3)), row)
        self.assertEqual(float(rows[-1]["power"]), 0.)

    def test_threshold_changes_only_detection_and_text(self):
        frame = tones([71, 74, 78], [.41, .32, .27])
        weights = [x * math.sin(math.pi*j/SIZE)**2 for j, x in enumerate(frame)]
        # Remove the DC component before calculating selected Hann energy.
        power = (math.fsum(x*x for x in weights) - math.fsum(weights)**2/SIZE) / (3*SIZE/8)
        audio = [v * math.sqrt(10**(db/10) / power)
                 for db in (-50.01, -49.99, -93.) for v in frame]
        default = self.check(audio)
        quiet = self.check(audio, floor=-240)
        high = self.check(audio, floor=0)
        self.assertEqual([r["chord"] for r in default], ["", "Bm", ""])
        self.assertEqual([r["chord"] for r in quiet], ["Bm"] * 3)
        self.assertEqual([r["chord"] for r in high], [""] * 3)
        for field in ("power", "coverage", "margin", "weakest"):
            self.assertEqual([r[field] for r in high], [r[field] for r in quiet])

    def test_retuned_key_and_partial_overlaps(self):
        x = tones([61, 65, 68], [.31, .38, .31], 432.)
        self.assertEqual(self.check(x, a4=432.)[0]["chord"], "C#")
        self.assertEqual(self.check(x, a4=432.*2**(1/12))[0]["chord"], "C")
        y = tones([64, 67, 71], [.28, .38, .34], 432.)
        self.check(x + y + x[:193], a4=432., hop=203, fft=2048, crop=True)
        self.check(y[:731], a4=432., hop=203, fft=2048, crop=True)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
