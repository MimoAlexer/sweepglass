"""Pitch-class power via a direct Hann DFT and octave-reduced tuning ratios."""

import csv
import math
from pathlib import Path
import random
import subprocess
import sys
import tempfile
import unittest

if __package__:
    from .test_loudness_oracle import wav
    from .test_window_numeric import dft
else:
    from test_loudness_oracle import wav
    from test_window_numeric import dft


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
NAMES = "C C# D D# E F F# G G# A A# B".split()
COLUMNS = [key.replace("#", "_sharp") for key in NAMES]
HEADER = "frame start_sample time_s power dominant share".split() + COLUMNS


def chroma(x, rate, window, fft, first, last, tuning):
    weights = [math.sin(math.pi*j/window)**2 for j in range(window)]
    bins = dft(x, weights, fft)
    scale = fft * math.fsum(w*w for w in weights)
    cells = [[] for _ in NAMES]
    powers = []
    for k in range(max(1, first), last+1):
        p = abs(bins[k])**2 * (1 if k == fft//2 else 2) / scale
        powers.append(p)
        # Strip integer octaves before dividing. The ratio is bounded
        # even when f/tuning overflows. A has zero-based class index 9.
        f, _ = math.frexp(k * rate / fft)
        a, _ = math.frexp(tuning)
        position = 9 + 12 * math.log2(f / a)
        below = math.floor(position)
        upper = position - below
        cells[below % 12].append((1-upper)*p)
        cells[(below+1) % 12].append(upper*p)
    return math.fsum(powers), [math.fsum(cell) for cell in cells]


def chord(size, pairs):
    return [math.fsum(a * math.cos(math.tau*k*j/size) for k, a in pairs)
            for j in range(size)]


class ChromaOracleTests(unittest.TestCase):
    def check(self, x, *, rate=7040, window=64, fft=64, hop=32, start=71,
              first=0, last=None, a4=None, side=False):
        tmp = tempfile.TemporaryDirectory(prefix="sweepglass chroma ")
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        source = root / "notes.wav"
        signal = [.875]*start + x + [-.75]*73
        channels = [signal, [-v for v in signal]] if side else [signal]
        source.write_bytes(wav(channels, rate, True))
        args = [BINARY, source, "--quiet", "--allow-float", "--channel", "side" if side else "mix",
                "--window", window, "--fft", fft, "--hop", hop,
                "--start-sample", start, "--end-sample", start+len(x)]
        last = fft//2 if last is None else last
        if first:
            args += ["--min-hz", (first-.25)*rate/fft]
        if last < fft//2:
            args += ["--max-hz", (last+.25)*rate/fft]
        if a4 is not None:
            args += ["--a4-hz", a4]

        def run(*controls):
            cmd = list(map(str, [*args, *controls]))
            proc = subprocess.run(cmd, cwd=root, capture_output=True, timeout=15)
            self.assertEqual(proc.returncode, 0, f"{cmd!r}\n{proc.stderr!r}")

        run("--chroma", "single.csv")
        run("--chroma", "combined.csv", "--spectrum", "bins.csv",
            "--floor-db", -1, "--peaks", "peaks.csv", "--features", "frames.csv")
        path = root / "single.csv"
        self.assertEqual(path.read_bytes(), (root / "combined.csv").read_bytes())
        with path.open(encoding="ascii", newline="") as f:
            reader = csv.DictReader(f)
            self.assertEqual(reader.fieldnames, HEADER)
            rows = list(reader)
        offsets = range(0, max(1, len(x) - window + 1), hop)
        self.assertEqual(len(rows), len(offsets))
        for t, offset in enumerate(offsets):
            row = rows[t]
            self.assertEqual((int(row["frame"]), int(row["start_sample"])), (t, start+offset))
            self.assertAlmostEqual(float(row["time_s"]), (start+offset+window/2)/rate, delta=1e-11)
            total, cells = chroma(x[offset:offset+window], rate, window, fft, first, last, a4 or 440)
            actual = [float(row[k]) for k in COLUMNS]
            self.assertTrue(all(v >= 0 and math.isfinite(v) for v in actual))
            self.assertTrue(math.isclose(float(row["power"]), total, rel_tol=1e-11, abs_tol=1e-25))
            self.assertTrue(math.isclose(math.fsum(actual), float(row["power"]), rel_tol=1e-12))
            if not total:
                self.assertEqual((row["dominant"], row["share"]), ("", ""))
                self.assertEqual(actual, [0.] * 12)
                continue
            for label, got, expected in zip(NAMES, actual, cells):
                self.assertAlmostEqual(got, expected, delta=total*2e-11, msg=(t, a4, label))
            # Different long-double implementations can resolve an
            # analytical half-semitone on opposite sides of the boundary.
            winner = NAMES.index(row["dominant"])
            self.assertLessEqual(max(cells) - cells[winner], 1e-14)
            self.assertAlmostEqual(float(row["share"]), max(cells)/total, delta=2e-11)
        return rows

    def test_chord_changes_and_octave_equivalence(self):
        x = (chord(256, [(16, .22), (32, .25), (20, .13), (24, .1)]) +
             chord(256, [(16, .08), (20, .5), (24, .12)]) +
             chord(256, [(16, .03), (20, .1), (24, .5)]))
        rows = self.check(x, window=256, fft=256, hop=256)
        self.assertEqual([r["dominant"] for r in rows], ["A", "C#", "E"])
        pair = chord(64, [(4, .5), (8, .25)])
        for k, amplitude in ((4, .5), (8, .25)):
            row, = self.check(pair, first=k, last=k)
            self.assertAlmostEqual(float(row["A"]), amplitude**2/3, delta=1e-13)
            self.assertAlmostEqual(float(row["share"]), 1., delta=1e-12)

    def test_dc_exclusion_and_nyquist_scaling(self):
        self.check([.5] * 64, last=0)
        # A constant frame projects onto both k=0 and k=1 under a periodic
        # Hann window. Removing k=0 must leave the first-bin contribution.
        row, = self.check([.5] * 16, window=16, fft=16, hop=16)
        self.assertAlmostEqual(float(row["A"]), .25/3, delta=1e-13)
        row, = self.check([.625, -.625] * 32, first=32, last=32)
        self.assertAlmostEqual(float(row["A"]), 2*.625**2/3, delta=1e-13)
        self.check([0.] * 101)

    def test_interpolation_across_b_to_c_and_extreme_octaves(self):
        x = chord(64, [(4, .5)])
        for offset in (2.25, 2.5, 2.75):
            row, = self.check(x, first=4, last=4, a4=440 * 2**(-offset/12))
            c = float(row["C"]) / float(row["power"])
            self.assertAlmostEqual(c, offset - 2, delta=1e-12)
        # This binary64 A4 is within 4e-20 relative error of 849*2**(-5/24).
        # Keep the boundary fixture independent of log2 rounding.
        row, = self.check(x, rate=13584, first=4, last=4, a4=734.8405402942154)
        self.assertAlmostEqual(float(row["B"]), float(row["C"]), delta=1e-14)
        self.assertAlmostEqual(float(row["share"]), .5, delta=1e-13)
        self.assertIn(row["dominant"], ("C", "B"))
        for octave in (-1025, -7, 9, 1015):
            with self.subTest(octave=octave):
                row, = self.check(x, first=4, last=4, a4=math.ldexp(440., octave))
                self.assertEqual(row["dominant"], "A")
                self.assertAlmostEqual(float(row["share"]), 1., delta=1e-11)

    def test_fractional_tuning_cropped_side_and_short_windows(self):
        rng = random.Random(172)
        x = [rng.uniform(-.8, .8) for _ in range(139)]
        self.check(x, rate=11003, window=32, fft=128, hop=9, first=3, last=57, a4=432., side=True)
        self.check(x[:11], rate=44101, window=32, fft=64, hop=13, start=0, a4=1e-306)
        self.check(x[:8], rate=44101, window=16, fft=64, hop=5, a4=1e308)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
