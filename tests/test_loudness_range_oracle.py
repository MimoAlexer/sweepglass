"""Whole-second loudness range from independently filtered sample energies."""

import csv
import io
from itertools import islice
import json
import math
from pathlib import Path
from statistics import quantiles
import subprocess
import sys
import tempfile
import unittest

if __package__:
    from .test_float_oracle import RATE, ieee
    from .test_loudness_oracle import FILTERS, displayed, filter_samples, level, wav
else:
    from test_float_oracle import RATE, ieee
    from test_loudness_oracle import FILTERS, displayed, filter_samples, level, wav


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
MONO_RATE = 11025


def tone(amplitudes, rate=MONO_RATE, hz=997):
    cycle = [math.sin(math.tau * hz * i / rate) for i in range(rate)]
    return [gain * x for gain in amplitudes for x in cycle]


def whole_second_windows(channels, weights, rate):
    # The filters run continuously from the selection start. Accumulate
    # one-second energies directly, with no history ticks or dB rounding.
    energy = [0.] * (len(channels[0]) // rate)
    shelf, highpass = FILTERS[rate]
    for x, weight in zip(channels, weights):
        filtered = filter_samples(filter_samples(x, shelf), highpass)
        for i in range(len(energy)):
            energy[i] += weight * math.fsum(y*y for y in islice(filtered, rate))
    return [math.fsum(energy[i:i+3]) / (3 * rate) for i in range(len(energy) - 2)]


def expected(powers):
    absolute = [p for p in powers if level(p) >= -70]
    relative = effective = low = high = spread = None
    levels = []
    if absolute:
        relative = level(math.fsum(absolute) / len(absolute)) - 20
        effective = max(-70., relative)
        levels = [level(p) for p in absolute if level(p) >= effective]
        if len(levels) == 1:
            low = high = levels[0]
        else:
            percentile = quantiles(levels, n=20, method="inclusive")
            low, high = percentile[1], percentile[18]
        spread = high - low
    return dict(windows=len(powers), absolute_windows=len(absolute), gated_windows=len(levels),
                relative_gate_lufs=relative, effective_gate_lufs=effective,
                low_lufs=low, high_lufs=high, range_lu=spread)


class LoudnessRangeTests(unittest.TestCase):
    def check(self, x, *, program=False):
        temp = tempfile.TemporaryDirectory(prefix="sweepglass lra ")
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        start = 379
        rate = RATE if program else MONO_RATE
        channels, weights = (x, [1, 0, 1.41]) if program else ([x], [1])
        padded = [[.75] * start + values + [-.75] * 1234 for values in channels]
        path = root / "signal.wav"
        path.write_bytes(ieee(padded, 64, 0x1c)[0] if program else wav(padded, rate, True))
        options = [BINARY, path, "--allow-float", "--quiet", "--start-sample", start,
                   "--end-sample", start + len(channels[0])]
        if program:
            options += ["--loudness-mode", "program", "--channel", "LFE"]

        def run(*flags):
            cmd = list(map(str, [*options, *flags]))
            proc = subprocess.run(cmd, cwd=root, capture_output=True, timeout=20)
            self.assertEqual(proc.returncode, 0, f"{cmd!r}\n{proc.stderr!r}")

        run("--loudness", "original.json", "--loudness-history", "base.csv")
        run("--loudness-range", "--loudness", "only.json")
        run("--loudness", "both.json", "--loudness-history", "both.csv", "--loudness-range",
            "--fft", 512, "--window", 256, "--hop", 91, "--min-hz", 2400, "--max-hz", 4100)
        report = (root / "both.json").read_bytes()
        self.assertEqual(report, (root / "only.json").read_bytes())
        doc = json.loads(report)
        measured = doc.pop("loudness_range")
        self.assertEqual(doc, json.loads((root / "original.json").read_bytes()))
        raw = (root / "base.csv").read_bytes()
        self.assertEqual(raw, (root / "both.csv").read_bytes())
        history = list(csv.DictReader(io.StringIO(raw.decode("ascii"))))
        ticks = history[29::10]
        powers = whole_second_windows(channels, weights, rate)
        self.assertEqual(len(ticks), len(powers))
        for second, (row, power) in enumerate(zip(ticks, powers), 3):
            self.assertEqual(int(row["tick"]), 10 * second)
            self.assertEqual(int(row["end_sample_exclusive"]), start + rate * second)
            if displayed(power) is None:
                self.assertEqual(row["short_term_lufs"], "")
            else:
                self.assertAlmostEqual(float(row["short_term_lufs"]), level(power), delta=2e-7)
        goal = expected(powers)
        self.assertEqual(set(measured), set(goal))
        for key, value in goal.items():
            if isinstance(value, float):
                self.assertAlmostEqual(measured[key], value, delta=2e-7, msg=key)
            else:
                self.assertEqual(measured[key], value, key)
        return measured, ticks

    def test_relative_gate_and_loud_partial_second(self):
        x = tone([0., 0., 0., .002, .002, .002, .002, .008,
                  .8, .2, .05, .75, .015, .003, .002, .001])
        result, _ = self.check(x + tone([.95])[:-1])
        self.assertEqual(result["windows"], 14)
        self.assertLess(result["absolute_windows"], result["windows"])
        self.assertLess(result["gated_windows"], result["absolute_windows"])
        self.assertGreater(result["gated_windows"], 2)
        self.assertGreater(result["effective_gate_lufs"], -70)
        self.assertEqual(result, self.check(x)[0])

    def test_absolute_floor_wins_for_soft_tones(self):
        result, _ = self.check(tone([.00015, .00015, .00015, .0008, .001, .0015, .002]))
        self.assertLess(result["relative_gate_lufs"], -70)
        self.assertEqual(result["effective_gate_lufs"], -70)
        self.assertLess(result["absolute_windows"], result["windows"])
        self.assertEqual(result["absolute_windows"], result["gated_windows"])
        self.assertGreater(result["range_lu"], 1)

    def test_two_weighted_windows_interpolate_in_lufs(self):
        # FC, LFE, BL. LFE is the selected analysis channel but contributes
        # no program energy. The late surround tone changes the second level.
        x = [tone([.125, .02, .015, .01], RATE, 401),
             tone([.95] * 4, RATE, 90),
             tone([0., .025, .03, .6], RATE, 1739)]
        result, ticks = self.check(x, program=True)
        self.assertEqual(result["gated_windows"], 2)
        lo, hi = sorted(float(t["short_term_lufs"]) for t in ticks)
        self.assertGreater(hi - lo, 5)
        self.assertAlmostEqual(result["range_lu"], .85 * (hi - lo), delta=1e-9)

    def test_incomplete_silent_and_below_gate(self):
        for signal in (tone([.6] * 3)[:-1], [0.] * (4 * MONO_RATE), tone([.00002] * 4)):
            with self.subTest(n=len(signal), sample=signal[1]):
                result, _ = self.check(signal)
                self.assertEqual(result["gated_windows"], 0)
                self.assertIsNone(result["range_lu"])

    def test_single_survivor_initial_and_after_silence(self):
        for signal in (tone([.3] * 3), tone([0., 0., 0., 0., .3])):
            with self.subTest(n=len(signal)):
                result, _ = self.check(signal)
                self.assertEqual(result["absolute_windows"], 1)
                self.assertEqual(result["range_lu"], 0.)
                self.assertEqual(result["low_lufs"], result["high_lufs"])


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
