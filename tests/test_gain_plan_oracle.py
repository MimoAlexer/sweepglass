"""Reference gain calculations from separate mono and stored-channel peak passes."""

import csv
import json
import math
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest

if __package__:
    from .test_float_oracle import RATE, ieee
    from .test_program_loudness_oracle import weighted_reference
else:
    from test_float_oracle import RATE, ieee
    from test_program_loudness_oracle import weighted_reference


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
START = 83
LENGTH = 6439


def tone(amp, frequency=997, length=LENGTH):
    return [amp * math.sin(math.tau * frequency * i / RATE) for i in range(length)]


def expected(target, ceiling, lufs, peak):
    ceiling = -1. if ceiling is None else ceiling
    plan = dict(target_lufs=target, ceiling_dbtp=ceiling,
                input_peak_dbtp=20 * math.log10(peak) if peak else None,
                requested_gain_db=None, peak_limit_db=None, gain_db=None, gain_linear=None,
                estimated_lufs=None, estimated_peak_dbtp=None, peak_limited=False)
    if lufs is not None:
        requested = target - lufs
        allowed = ceiling - plan["input_peak_dbtp"]
        db = min(requested, allowed)
        plan.update(requested_gain_db=requested, peak_limit_db=allowed, gain_db=db,
                    gain_linear=10**(db / 20), estimated_lufs=lufs + db,
                    estimated_peak_dbtp=plan["input_peak_dbtp"] + db,
                    peak_limited=allowed < requested)
    return plan


class GainPlanTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="sweepglass gain ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def run_cli(self, *args):
        with tempfile.TemporaryDirectory(dir=self.root) as folder:
            cmd = list(map(str, [BINARY, *args, "--quiet", "--allow-float"]))
            proc = subprocess.run(cmd, capture_output=True, cwd=folder, timeout=20)
            self.assertEqual(proc.returncode, 0, f"{cmd!r}\n{proc.stderr!r}")
            results = {}
            for path in Path(folder).iterdir():
                if path.suffix == ".json":
                    results[path.name] = json.loads(path.read_bytes())
                elif path.suffix == ".csv":
                    with path.open(encoding="ascii", newline="") as f:
                        results[path.name] = list(csv.DictReader(f))
                else:
                    results[path.name] = path.read_bytes()
            return results

    def measure(self, channels, chosen, *, mode="signal", mask=None, options=(), weights=None):
        n = len(chosen)
        padded = [[.875] * START + x + [-.875] * 51 for x in channels]
        path = self.root / "input.wav"
        path.write_bytes(ieee(padded, 64, mask)[0])
        self.args = [path, "--start-sample", START, "--end-sample", START + n,
                     "--loudness-mode", mode, *options]
        base = self.run_cli(*self.args, "--loudness", "before.json",
                            "--float-audio", "mono.wav")
        self.before = base["before.json"]
        self.lufs = self.before["integrated_lufs"]
        self.assertEqual(base["mono.wav"][58:], struct.pack(f"<{n}d", *chosen))
        if mode == "signal":
            channels, weights = [chosen], [1]
            mono = self.root / "selected.wav"
            mono.write_bytes(base["mono.wav"])
            meters = self.run_cli(mono, "--true-peaks", "tp.csv")["tp.csv"]
        else:
            meters = self.run_cli(path, "--start-sample", START, "--end-sample", START + n,
                                  "--true-peaks", "tp.csv")["tp.csv"]
        reference, _ = weighted_reference(channels, weights, RATE)
        if reference["integrated_lufs"] is None:
            self.assertIsNone(self.lufs)
        else:
            self.assertAlmostEqual(self.lufs, reference["integrated_lufs"], delta=2e-7)
        # Exclude unselected pair channels. Program includes every speaker,
        # even channels that contributed no energy to the weighting pass.
        self.peak = max(float(r["true_peak"]) for i, r in enumerate(meters)
                        if mode != "pair" or weights[i])

    def verify(self, target, ceiling=None):
        controls = ["--target-lufs", target]
        if ceiling is not None:
            controls.extend(["--ceiling-dbtp", ceiling])
        doc = self.run_cli(*self.args, *controls, "--loudness", "gain.json")["gain.json"]
        actual = doc.pop("gain_plan")
        self.assertEqual(doc, self.before)
        goal = expected(target, ceiling, self.lufs, self.peak)
        self.assertEqual(set(actual), set(goal))
        for key, value in goal.items():
            if value is None or isinstance(value, bool):
                self.assertIs(actual[key], value, key)
            else:
                self.assertTrue(math.isclose(actual[key], value, rel_tol=1e-12, abs_tol=1e-12),
                                (key, actual[key], value))
        return actual

    def remeasure(self, x, plan):
        gained = [v * plan["gain_linear"] for v in x]
        path = self.root / "gained.wav"
        path.write_bytes(ieee([gained], 64)[0])
        out = self.run_cli(path, "--true-peaks", "tp.csv", "--loudness", "applied.json")
        self.assertAlmostEqual(out["applied.json"]["integrated_lufs"],
                               plan["estimated_lufs"], delta=1e-9)
        self.assertAlmostEqual(float(out["tp.csv"][0]["true_peak_dbtp"]),
                               plan["estimated_peak_dbtp"], delta=1e-9)

    def test_side_intersample_burst_in_unmetered_tail_and_applied_gain(self):
        # A late burst changes the peak constraint but lies beyond the
        # final whole tenth contributing to the loudness calculation.
        side = tone(.18)
        for i in range(5650, LENGTH):
            d = i - 6143.5
            side[i] = .48 * math.cos(math.pi * d / 2) * math.exp(-(d / 17)**2)
        common = tone(.42, 263)
        left = [a + b for a, b in zip(common, side)]
        right = [a - b for a, b in zip(common, side)]
        chosen = [(l - r) / 2 for l, r in zip(left, right)]
        self.measure([left, right], chosen, options=("--channel", "side"))
        self.assertGreater(self.peak, 1.3 * max(map(abs, chosen)))
        simple = self.verify(-16.)
        self.assertFalse(simple["peak_limited"])
        self.assertGreater(simple["gain_linear"], 1.)
        self.remeasure(chosen, simple)
        limited = self.verify(0.)
        self.assertTrue(limited["peak_limited"])
        self.remeasure(chosen, limited)
        quiet = self.verify(-23., -30.)
        self.assertLess(quiet["gain_linear"], 1.)
        self.assertTrue(quiet["peak_limited"])
        self.remeasure(chosen, quiet)

    def test_exact_unity_peak_and_strict_gain_tie(self):
        x = tone(.25)
        x[5800:] = [0.] * (LENGTH - 5800)
        x[6100] = 1.
        self.measure([x], x)
        self.assertEqual(self.peak, 1.)
        tied = self.verify(self.lufs, 0.)
        self.assertFalse(tied["peak_limited"])
        self.assertEqual(tied["gain_linear"], 1.)
        self.assertTrue(self.verify(math.nextafter(self.lufs, 0.), 0.)["peak_limited"])
        self.assertFalse(self.verify(-70., 0.)["peak_limited"])

    def test_program_peak_counts_lfe_while_pair_ignores_it(self):
        data = [tone(.08, 601), tone(.21, 1277), tone(.04, 241), [0.] * LENGTH]
        weights = [1, 1, 1, 0]
        opts = dict(mode="program", mask=15, options=("--channel", "FC"), weights=weights)
        self.measure(data, data[2], **opts)
        baseline = self.verify(-10., -2.)
        self.assertFalse(baseline["peak_limited"])
        data[3][6200:6202] = [.93, .93]
        self.measure(data, data[2], **opts)
        loud = self.verify(-10., -2.)
        self.assertEqual(loud["requested_gain_db"], baseline["requested_gain_db"])
        self.assertGreater(loud["input_peak_dbtp"], 0.)
        self.assertTrue(loud["peak_limited"])
        plans = []
        for pair in ("FL,FR", "2,1"):
            self.measure(data, data[3], mode="pair", mask=15, weights=[1, 1, 0, 0],
                         options=("--pair", pair, "--channel", "LFE"))
            plans.append(self.verify(-10., -2.))
        self.assertEqual(plans[0], plans[1])
        self.assertFalse(plans[0]["peak_limited"])
        self.assertLess(plans[0]["input_peak_dbtp"], -13.)

    def test_unknown_loudness_with_and_without_a_measurable_peak(self):
        for x in (tone(.2, length=101), tone(1e-5), [0.] * LENGTH):
            with self.subTest(length=len(x), amplitude=max(x)):
                self.measure([x], x)
                plan = self.verify(-18.)
                self.assertIsNone(plan["gain_linear"])
                self.assertEqual(plan["input_peak_dbtp"] is None, not any(x))


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
