"""Check mel filter support and energy using direct windowed Fourier sums."""

import csv
from decimal import Decimal, localcontext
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
FIELDS = ("frame,start_sample,time_s,band,lower_hz,center_hz,upper_hz,bins,"
          "power,rms,rms_dbfs").split(",")


def filters(rate, fft, first, last, bands):
    # Equal differences in log1p(f/700) are geometric spacing of f+700.
    # High precision keeps exact bin coincidences stable after rounding.
    with localcontext() as context:
        context.prec = 50
        step = Decimal(rate) / fft
        low, high = first * step, last * step
        ratio = (700 + high) / (700 + low)
        knots = [float(low)]
        for i in range(1, bands + 1):
            knots.append(float((700 + low) * ratio**(Decimal(i)/(bands+1)) - 700))
        knots.append(float(high))
    for a, b, c in zip(knots, knots[1:], knots[2:]):
        weights = []
        for k in range(first, last+1):
            hz = rate * k / fft
            if a < hz < c:
                weights.append((k, (hz-a)/(b-a) if hz <= b else (c-hz)/(c-b)))
        yield a, b, c, weights


def projected(signal, window, fft):
    taper = [math.sin(math.pi * j / window)**2 for j in range(window)]
    raw = dft(signal, taper, fft)
    scale = fft * math.fsum(v*v for v in taper)
    return [abs(v)**2 * (1 if k in (0, fft//2) else 2) / scale
            for k, v in enumerate(raw)]


class MelOracleTests(unittest.TestCase):
    def check(self, signal, rate, window, fft, hop, *, first=0, last=None, bands=None,
              start=29, side=False):
        temp = tempfile.TemporaryDirectory(prefix="sweepglass mel ")
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        source = root / "source.wav"
        n = len(signal)
        padded = [.875] * start + signal + [-.75] * 37
        channels = [padded, [-v for v in padded]] if side else [padded]
        source.write_bytes(wav(channels, rate, True))
        last = fft // 2 if last is None else last
        args = [BINARY, source, "--quiet", "--allow-float", "--fft", fft,
                "--window", window, "--hop", hop, "--start-sample", start,
                "--end-sample", start + n, "--channel", "side" if side else "mix"]
        # Nonaligned requested limits must snap to selected bin centers.
        if first:
            args += ["--min-hz", (first-.25) * rate / fft]
        if last < fft // 2:
            args += ["--max-hz", (last+.25) * rate / fft]

        def run(*options, status=0):
            cmd = list(map(str, [*args, *options]))
            proc = subprocess.run(cmd, cwd=root, capture_output=True, timeout=20)
            self.assertEqual(proc.returncode, status, f"{cmd!r}\n{proc.stderr!r}")

        count = 40 if bands is None else bands
        settings = [] if bands is None else ["--mel-bands", bands]
        if first == last:
            run("--mel", "one.csv", *settings, status=2)
            self.assertFalse((root / "one.csv").exists())
            return
        run("--mel", "single.csv", *settings)
        run("--mel", "both.csv", "--mel-bands", count, "--spectrum", "all.csv",
            "--png", "small.png", "--max-width", 2, "--max-height", 3)
        self.assertEqual((root / "single.csv").read_bytes(), (root / "both.csv").read_bytes())
        with (root / "single.csv").open(encoding="ascii", newline="") as f:
            reader = csv.DictReader(f)
            self.assertEqual(reader.fieldnames, FIELDS)
            rows = list(reader)
        bank = list(filters(rate, fft, first, last, count))
        offsets = range(0, max(1, n - window + 1), hop)
        self.assertEqual(len(rows), count * len(offsets))
        for frame, offset in enumerate(offsets):
            powers = projected(signal[offset:offset+window], window, fft)
            for band, (lo, center, hi, taps) in enumerate(bank):
                r = rows[count * frame + band]
                label = (frame, band)
                self.assertEqual([int(r[key]) for key in ("frame", "start_sample", "band", "bins")],
                                 [frame, start + offset, band, len(taps)], label)
                self.assertAlmostEqual(float(r["time_s"]), (start + offset + window/2) / rate,
                                       delta=1e-11)
                for key, hz in (("lower_hz", lo), ("center_hz", center), ("upper_hz", hi)):
                    self.assertAlmostEqual(float(r[key]), hz, delta=1e-9, msg=(label, key))
                goal = math.fsum(w * powers[k] for k, w in taps)
                power, rms = float(r["power"]), float(r["rms"])
                self.assertTrue(math.isclose(power, goal, rel_tol=3e-10, abs_tol=1e-26),
                                (label, power, goal))
                self.assertTrue(math.isclose(rms, math.sqrt(goal), rel_tol=2e-10, abs_tol=1e-13),
                                (label, rms, math.sqrt(goal)))
                if not taps or not any(powers):
                    self.assertEqual((power, rms), (0., 0.))
                if power == 0.:
                    self.assertEqual(r["rms_dbfs"], "-inf")
                else:
                    self.assertAlmostEqual(float(r["rms_dbfs"]), 10*math.log10(power),
                                           delta=1e-9, msg=label)
        return rows

    def test_odd_rate_cropped_side_overlaps_and_skipped_tail(self):
        rng = random.Random(5057)
        x = [rng.uniform(-.85, .85) for _ in range(102)]
        self.check(x, 11003, 32, 128, 13, first=3, last=51, bands=11, side=True)
        self.check(x, 44100, 64, 64, 18, bands=1, start=0)

    def test_exact_knots_and_equal_tone_split(self):
        # The shifted endpoints 700 and 5600 have ratio 8. With two
        # triangles the internal knots coincide with bins 4 and 12.
        x = [.5 * math.cos(math.tau * i / 8) for i in range(64)]
        rows = self.check(x, 11200, 64, 64, 16, last=28, bands=2)
        self.assertEqual([int(r["bins"]) for r in rows], [11, 23])
        for row in rows:
            self.assertAlmostEqual(float(row["power"]), .0625, delta=1e-12)

    def test_default_count_and_short_zero_padded_selection(self):
        rows = self.check([.5, -.25, 0., .75, -.3], 8001, 32, 128, 9)
        self.assertEqual(len(rows), 40)
        self.assertGreater(sum(float(r["power"]) for r in rows), 0)
        self.check([.75], 96000, 16, 16, 7, bands=6)

    def test_undersampled_filters_and_silence(self):
        x = [.5 if i == 8 else 0. for i in range(16)]
        sparse = self.check(x, 44100, 16, 16, 8, bands=256)
        occupied = [r for r in sparse if int(r["bins"])]
        self.assertTrue(0 < len(occupied) < 16)
        empty = self.check(x, 8000, 16, 16, 5, first=4, last=5, bands=3)
        self.assertTrue(all(int(r["bins"]) == 0 for r in empty))
        silent = self.check([0.] * 55, 12001, 32, 64, 8, bands=7)
        self.assertTrue(all(r["rms_dbfs"] == "-inf" for r in silent))

    def test_one_bin_selection_is_rejected(self):
        self.check([.75] * 41, 16000, 32, 64, 16, first=7, last=7, bands=1)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
