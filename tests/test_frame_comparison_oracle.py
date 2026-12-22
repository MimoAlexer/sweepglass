"""Independent integer-energy and exhaustive-lag checks for --compare-frames."""

import math
from pathlib import Path
import random
import subprocess
import sys
import tempfile
import unittest

if __package__:
    from .test_comparison_oracle import pcm, table
    from .test_float_oracle import RATE, ieee
else:
    from test_comparison_oracle import pcm, table
    from test_float_oracle import RATE, ieee


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
HEADER = ("frame,start_sample,reference_start_sample,time_s,reference_time_s,valid_samples,"
          "reference_rms,input_rms,difference_rms,difference_peak,peak_offset,level_change_db,"
          "signal_error_db,correlation,max_lag,lag_samples,lag_ms,lag_correlation,runner_up_abs").split(",")


def measurements(reference, signal, bound):
    # All fixture values are dyadic. Scale once, then accumulate exact signed
    # sums in Python integers, including very small errors under a loud input.
    n = len(reference)
    scale = max(v.as_integer_ratio()[1] for v in reference + signal)
    a = [int(v * scale) for v in reference]
    b = [int(v * scale) for v in signal]
    delta = [abs(x - y) for x, y in zip(a, b)]
    peak = max(delta)
    aa, bb, dd = [sum(s * s for s in v) for v in (a, b, delta)]
    sa, sb = sum(a), sum(b)
    left = [n * x - sa for x in a]
    right = [n * y - sb for y in b]
    product = sum(x * x for x in left) * sum(y * y for y in right)
    stats = dict(reference_rms=math.sqrt(aa / n) / scale, input_rms=math.sqrt(bb / n) / scale,
                 difference_rms=math.sqrt(dd / n) / scale, difference_peak=peak / scale,
                 peak_offset=delta.index(peak), level_change_db=10 * math.log10(bb / aa) if aa and bb else None,
                 signal_error_db=10 * math.log10(aa / dd) if aa and dd else None,
                 correlation=None, max_lag=bound, lag_samples=None, lag_ms=None,
                 lag_correlation=None, runner_up_abs=None)
    if not product:
        return stats
    denominator = math.sqrt(product)
    dots = {lag: sum(left[i] * right[i + lag] for i in range(n) if 0 <= i + lag < n)
            for lag in range(-bound, bound + 1)}
    stats["correlation"] = dots[0] / denominator
    if n >= 4:
        best = max(map(abs, dots.values()))
        ties = [lag for lag, value in dots.items() if (best - abs(value))**2 * 10**24 <= product]
        winner = min(ties, key=lambda lag: (abs(lag), lag))
        runner = max(abs(value) for lag, value in dots.items() if lag != winner)
        stats.update(lag_samples=winner, lag_ms=winner * 1000 / RATE,
                     lag_correlation=dots[winner] / denominator, runner_up_abs=runner / denominator)
    return stats


class FrameComparisonTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="sweepglass frame comparison ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def run_cli(self, source, *args):
        command = [BINARY, source, "--force", "--quiet", *args]
        proc = subprocess.run(list(map(str, command)), cwd=self.root, capture_output=True, timeout=20)
        self.assertEqual(proc.returncode, 0, f"{proc.args!r}\n{proc.stderr!r}")

    def check(self, reference, signal, *, m=32, hop=11, limit=None, start=19, ref_start=None,
              source_data=None, reference_data=None, extra=()):
        self.assertEqual(len(reference), len(signal))
        origin = start if ref_start is None else ref_start
        source, ref = self.root / "primary.wav", self.root / "other.wav"
        source.write_bytes(source_data or pcm([[.875] * start + signal + [-.75] * m]))
        ref.write_bytes(reference_data or pcm([[-.875] * origin + reference + [.5] * 17]))
        grid = ["--fft", 2 * m, "--window", m, "--hop", hop]
        if limit is not None:
            grid.extend(["--max-lag", limit])
        output = self.root / "differences.csv"
        options = [*grid, "--start-sample", start, "--end-sample", start + len(signal),
                   "--reference", ref, "--compare-frames", output, *extra]
        if ref_start is not None:
            options += ["--reference-start", ref_start]
        self.run_cli(source, *options)
        standalone = output.read_bytes()
        self.run_cli(source, *options, "--compare", "spectrum.csv", "--features", "features.csv",
                     "--min-hz", RATE / (2 * m), "--max-hz", RATE / (2 * m))
        self.assertEqual(output.read_bytes(), standalone)
        self.assertEqual(len(table(self.root / "spectrum.csv")[1]), 1)
        header, rows = table(output)
        self.assertEqual(header, HEADER)
        stereo = self.root / "physical stereo.wav"
        stereo.write_bytes(ieee([reference, signal], 64)[0])
        self.run_cli(stereo, *grid, "--allow-float", "--delay", "delay.csv")
        _, control = table(self.root / "delay.csv")
        starts = range(0, max(1, len(signal) - m + 1), hop)
        self.assertEqual(len(rows), len(starts))
        self.assertEqual(len(control), len(starts))
        for i, (row, other, offset) in enumerate(zip(rows, control, starts)):
            valid = min(m, len(signal) - offset)
            bound = min(valid // 2, limit if limit is not None else min(64, m // 2))
            a, b = reference[offset:offset + m], signal[offset:offset + m]
            expected = measurements(a, b, bound)
            expected.update(frame=i, start_sample=start + offset, reference_start_sample=origin + offset,
                            time_s=(start + offset + m // 2) / RATE, valid_samples=valid,
                            reference_time_s=(origin + offset + m // 2) / RATE)
            for field, goal in expected.items():
                value = row[field]
                if goal is None:
                    self.assertEqual(value, "", (i, field))
                elif isinstance(goal, int):
                    self.assertEqual(int(value), goal, (i, field))
                else:
                    tolerance = 0 if field.endswith("_rms") or field == "difference_peak" else 1e-11
                    self.assertTrue(math.isclose(float(value), goal, rel_tol=2e-11, abs_tol=tolerance),
                                    (i, field, value, goal))
            for field in ("max_lag", "lag_samples", "lag_ms", "lag_correlation", "runner_up_abs"):
                key = "correlation" if field == "lag_correlation" else field
                self.assertEqual(row[field], other[key], (i, field))
        return rows

    def test_signed_known_delay_with_dc_offsets_and_reversed_polarity(self):
        x = [0.] * 64
        x[12], x[19], x[31], x[49] = .5, -.5, -.25, .25
        r = [v + .25 for v in x]
        for lag, sign in ((5, 1), (-7, 1), (5, -1)):
            with self.subTest(lag=lag, sign=sign):
                y = [sign * .5 * x[i - lag] - .125 if 0 <= i - lag < 64 else -.125
                     for i in range(64)]
                row, = self.check(r, y, m=64, hop=64, limit=8, ref_start=0)
                self.assertEqual(int(row["lag_samples"]), lag)
                self.assertEqual(float(row["lag_correlation"]), sign)
                self.assertNotEqual(row["lag_correlation"], row["correlation"])
        bounded, = self.check(r, y, m=64, hop=64, limit=3, ref_start=7)
        self.assertLessEqual(abs(int(bounded["lag_samples"])), 3)

    def test_identity_inversion_level_and_zero_operands(self):
        a = [.25, -.125, .5, -.5] * 8
        zeros = [0.] * 32
        rows = self.check(a * 4 + zeros * 2, a + [-v for v in a] + [v / 2 for v in a]
                          + zeros + a + zeros, hop=32)
        self.assertEqual(int(rows[0]["peak_offset"]), 0)
        self.assertEqual(rows[0]["signal_error_db"], "")
        self.assertEqual(float(rows[1]["correlation"]), -1)
        self.assertAlmostEqual(float(rows[2]["level_change_db"]), 20 * math.log10(.5))
        self.assertAlmostEqual(float(rows[2]["signal_error_db"]), 20 * math.log10(2))
        for row in rows[3:]:
            self.assertEqual(row["level_change_db"], "")

    def test_frame_edges_and_equal_peak_offsets(self):
        r = [.125] * 32
        y = [.625] + r[1:-1] + [-.375]
        row, = self.check(r, y, hop=32, ref_start=47)
        self.assertEqual(int(row["peak_offset"]), 0)
        self.assertEqual(float(row["difference_rms"]), .125)
        self.assertEqual(row["correlation"], "")

    def test_short_valid_windows_and_clamped_max_lag(self):
        rng = random.Random(716)
        a, b = [[rng.randint(-31000, 31000) / 32768 for _ in range(47)] for _ in range(2)]
        for length in (1, 2, 3, 4, 7, 17, 31, 32, 41, 47):
            with self.subTest(length=length):
                self.check(a[:length], b[:length], limit=15, ref_start=73)

    def test_reference_default_mix_speaker_and_independent_target_pair(self):
        rng = random.Random(650)
        a, b, c, d = [[rng.randint(-26000, 26000) / 32768 for _ in range(175)] for _ in range(4)]
        signal = [(b[i] - a[i]) / 2 for i in range(6, 137)]
        for mode, reference in ((None, [(u + v) / 2 for u, v in zip(c, d)]),
                                ("side", [(u - v) / 2 for u, v in zip(c, d)]),
                                ("fR", d), (1, c)):
            with self.subTest(mode=mode):
                flags = ["--channel", "side", "--pair", "2,1", "--allow-float"]
                if mode is not None:
                    flags += ["--reference-channel", mode]
                self.check(reference[29:160], signal, start=6, ref_start=29, limit=7,
                           source_data=pcm([a, b]), reference_data=ieee([c, d], 32, 3, True)[0],
                           extra=flags)

    def test_sub_pcm32_residual_and_long_window_default_lag(self):
        rng = random.Random(1753)
        a = [rng.randrange(-27000, 27000) / 32768 for _ in range(387)]
        eps = 2**-43
        b = [s + (eps if i % 2 else -eps) for i, s in enumerate(a)]
        rows = self.check(a, b, m=256, hop=61, start=11, ref_start=31,
                          source_data=ieee([[.25] * 11 + b], 64)[0],
                          reference_data=ieee([[-.75] * 31 + a], 64)[0], extra=("--allow-float",))
        for row in rows:
            self.assertEqual(int(row["max_lag"]), 64)
            self.assertEqual(float(row["difference_rms"]), eps)
            self.assertEqual(int(row["peak_offset"]), 0)
            self.assertGreater(float(row["signal_error_db"]), 240)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
