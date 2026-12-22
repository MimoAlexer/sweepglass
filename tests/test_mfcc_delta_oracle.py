"""Windowed least-squares slopes and accelerations of independent MFCCs."""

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
    from .test_mel_oracle import filters, projected
    from .test_mfcc_oracle import mirror_projection
else:
    from test_loudness_oracle import wav
    from test_mel_oracle import filters, projected
    from test_mfcc_oracle import mirror_projection


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
RATE = 11003
START = 81


def slopes(series, radius):
    # Fit y = intercept + slope*x independently to each local column.
    # Construct a fresh finite extension on every call, including pass two.
    padded = [series[0]] * radius + series + [series[-1]] * radius
    length = 2*radius + 1
    xmean = math.fsum(range(length)) / length
    centered = [x - xmean for x in range(length)]
    variance = math.fsum(x*x for x in centered)

    def fit(y):
        mean = math.fsum(y) / length
        return math.fsum(x * (v - mean) for x, v in zip(centered, y)) / variance

    return [[fit(column) for column in zip(*padded[i:i+length])] for i in range(len(series))]


def impulses(gains):
    return [v for gain in gains for v in [0.] * 16 + [gain] + [0.] * 15]


class MfccDeltaTests(unittest.TestCase):
    def check(self, x, window, fft, hop, *, bands=None, count=None, radius=None,
              floor=None, first=0, last=None):
        temp = tempfile.TemporaryDirectory(prefix="sweepglass delta ")
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        source = root / "source.wav"
        # Unrelated data immediately outside the crop must not enter
        # either the finite regression context or the last padded frame.
        left = [.875] * START + x + [-.75] * 111
        source.write_bytes(wav([left, [-v for v in left]], RATE, True))
        args = [BINARY, source, "--allow-float", "--channel", "side", "--quiet",
                "--start-sample", START, "--end-sample", START + len(x),
                "--window", window, "--fft", fft, "--hop", hop]
        last = fft // 2 if last is None else last
        if first:
            args += ["--min-hz", (first-.25) * RATE/fft]
        if last < fft // 2:
            args += ["--max-hz", (last+.25) * RATE/fft]
        for key, value in (("--mel-bands", bands), ("--mfcc-count", count),
                           ("--mfcc-floor-db", floor)):
            if value is not None:
                args += [key, value]

        def run(*flags):
            cmd = list(map(str, [*args, *flags]))
            proc = subprocess.run(cmd, cwd=root, capture_output=True, timeout=20)
            self.assertEqual(proc.returncode, 0, f"{cmd!r}\n{proc.stderr!r}")

        b = bands or 40
        c = count or min(13, b)
        r = radius or 2
        minimum = (-100. if floor is None else floor) * math.log(10) / 10
        flags = [] if radius is None else ["--delta-radius", r]
        run("--mfcc", "static.csv")
        run("--mfcc-deltas", "deltas.csv", *flags)
        run("--mfcc", "combined.csv", "--mfcc-deltas", "joint.csv",
            "--delta-radius", r, "--mel", "bands.csv")
        for a, other in (("static", "combined"), ("deltas", "joint")):
            self.assertEqual((root / (a + ".csv")).read_bytes(), (root / (other + ".csv")).read_bytes())
        with (root / "static.csv").open(encoding="ascii", newline="") as f:
            static = list(csv.reader(f))[1:]
        with (root / "deltas.csv").open(encoding="ascii", newline="") as f:
            header, *rows = csv.reader(f)
        self.assertEqual(header, ["frame", "start_sample", "time_s"] +
                         [prefix + str(i) for prefix in ("d", "dd") for i in range(c)])
        offsets = range(0, max(1, len(x)-window+1), hop)
        self.assertEqual((len(rows), len(static)), (len(offsets), len(offsets)))
        bank = [weights for _, _, _, weights in filters(RATE, fft, first, last, b)]
        direct = []
        observed = []
        for frame, offset in enumerate(offsets):
            row = rows[frame]
            self.assertEqual(row[:3], static[frame][:3])
            self.assertEqual(row[:2], [str(frame), str(START + offset)])
            self.assertAlmostEqual(float(row[2]), (START + offset + window/2)/RATE, delta=1e-11)
            self.assertEqual(len(row), 3 + 2*c)
            observed.append(list(map(float, row[3:])))
            energies = projected(x[offset:offset+window], window, fft)
            mel = [math.fsum(w * energies[k] for k, w in taps) for taps in bank]
            logs = [max(minimum, math.log(p)) if p else minimum for p in mel]
            direct.append(mirror_projection(logs)[:c])

        # Separate the numerical projection tolerance from the tighter
        # check of both regressions on the exact exported static series.
        exported = [list(map(float, row[3:])) for row in static]
        for series, tolerance in ((direct, 1e-9), (exported, 5e-12)):
            velocity = slopes(series, r)
            acceleration = slopes(velocity, r)
            for t, (v, a) in enumerate(zip(velocity, acceleration)):
                for j, value in enumerate(v + a):
                    self.assertAlmostEqual(observed[t][j], value, delta=tolerance, msg=(r, t, j))
        return observed

    def test_log_amplitude_ramp_has_known_endpoint_slopes(self):
        x = impulses([2.**(i - 10) for i in range(9)])
        rows = self.check(x, 32, 128, 32, bands=7, radius=1, floor=-200)
        step = 2 * math.log(2) * math.sqrt(7)
        for t, row in enumerate(rows):
            self.assertAlmostEqual(row[0], step / 2 if t in (0, 8) else step, delta=1e-10)
            factor = .25 if t < 2 else (-.25 if t >= 7 else 0.)
            self.assertAlmostEqual(row[7], factor * step, delta=1e-10)
            for value in row[1:7] + row[8:]:
                self.assertAlmostEqual(value, 0., delta=1e-10)

    def test_two_frames_expose_finite_second_pass_padding(self):
        x = impulses([.125, .5])
        for radius in (1, 2, 16):
            with self.subTest(radius=radius):
                rows = self.check(x, 32, 64, 32, bands=1, radius=radius)
                for delta, second in rows:
                    self.assertAlmostEqual(delta, 3 * math.log(4) / (2*radius + 1), delta=1e-11)
                    self.assertEqual(second, 0.)

    def test_default_short_and_silent_series(self):
        for x in ([.25, 0., -.5, .125], [0.] * 96):
            with self.subTest(length=len(x)):
                rows = self.check(x, 32, 64, 9)
                self.assertTrue(all(row == [0.] * 26 for row in rows))

    def test_streaming_transition_lengths_and_maximum_columns(self):
        rng = random.Random(170)
        for frames in (3, 15, 16, 17, 31, 32, 33, 36):
            with self.subTest(frames=frames):
                x = [rng.uniform(-.5, .5) for _ in range(16 + 5*(frames-1) + 3)]
                self.check(x, 16, 32, 5, bands=6, count=4, radius=16, floor=-91.25)
        self.check(impulses([.125, .5, .25]), 32, 32, 32, bands=256, count=256)

    def test_chirp_cropped_side_with_floor_and_padded_fft(self):
        rng = random.Random(3170)
        x = [(math.sin(.041*i + .002*i*i) + .02 * rng.uniform(-1, 1))
             * (.62 if i % 173 < 103 else .00002) for i in range(512)]
        values = self.check(x, 32, 128, 11, bands=19, count=9, floor=-71.25,
                            first=3, last=52)
        self.assertTrue(any(abs(v) > 1. for row in values for v in row[1:9]))
        self.assertTrue(any(abs(v) > .01 for row in values for v in row[10:]))


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
