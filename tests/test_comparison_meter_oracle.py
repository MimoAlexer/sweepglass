"""Verify whole-selection comparison metrics and threshold exit behavior."""

import json
import math
from pathlib import Path
import random
import struct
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
FRAME_FIELDS = ("reference_rms", "input_rms", "difference_rms", "difference_peak",
                "peak_offset", "level_change_db", "signal_error_db", "correlation")


def expected(reference, signal, limit):
    # All integers share a denominator that is a power of two. Correlation
    # uses exact centered integer moments to avoid high-DC cancellation.
    n = len(reference)
    scale = max(v.as_integer_ratio()[1] for v in reference + signal)

    def codes(seq):
        for value in seq:
            numerator, divisor = value.as_integer_ratio()
            yield numerator * (scale // divisor)

    a, b = list(codes(reference)), list(codes(signal))
    errors = [x - y for x, y in zip(b, a)]
    absolute = list(map(abs, errors))
    num, den = limit.as_integer_ratio()
    exceeded = [i for i, v in enumerate(absolute) if v * den > num * scale]
    aa, bb, dd = [sum(v * v for v in seq) for seq in (a, b, errors)]
    cross = n * sum(x * y for x, y in zip(a, b)) - sum(a) * sum(b)
    product = (n * aa - sum(a)**2) * (n * bb - sum(b)**2)
    peak = max(absolute)
    normalization = n * scale * scale
    correlation = None
    if product:
        magnitude = math.sqrt(cross * cross / product)
        correlation = -magnitude if cross < 0 else magnitude
    return dict(samples=n, changed_samples=sum(v != 0 for v in errors),
                exceeded_samples=len(exceeded), peak_offset=absolute.index(peak),
                first_exceeded_offset=exceeded[0] if exceeded else None,
                last_exceeded_offset=exceeded[-1] if exceeded else None,
                reference_rms=math.sqrt(aa / normalization), input_rms=math.sqrt(bb / normalization),
                difference_rms=math.sqrt(dd / normalization), difference_peak=peak / scale,
                difference_mean=sum(errors) / (n * scale), difference_mae=sum(absolute) / (n * scale),
                level_change_db=10 * math.log10(bb / aa) if aa and bb else None,
                signal_error_db=10 * math.log10(aa / dd) if aa and dd else None,
                correlation=correlation,
                error_limit=limit, within_limit=not exceeded)


def unique_keys(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate summary field")
    return result


class ComparisonMeterTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="sweepglass meter ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.version = subprocess.check_output([BINARY, "--version"], text=True, timeout=10).split()[-1]

    def verify(self, field, observed, desired):
        if desired is None or isinstance(desired, bool):
            self.assertIs(observed, desired, field)
        elif isinstance(desired, int):
            self.assertIs(type(observed), int, field)
            self.assertEqual(observed, desired, field)
        elif not isinstance(desired, float) or field in ("error_limit", "difference_peak"):
            self.assertEqual(observed, desired, field)
        else:
            tol = 1e-11 if field.endswith("_db") or field == "correlation" else 0.
            self.assertTrue(math.isclose(observed, desired, rel_tol=2e-11, abs_tol=tol),
                            (field, observed, desired))

    def check(self, reference, signal, *, limit=None, start=13, ref_start=None,
              floating=False, routed=False):
        self.assertEqual(len(reference), len(signal))
        origin = start if ref_start is None else ref_start
        # Use fresh paths for each command, including each expected status 3.
        work = Path(tempfile.mkdtemp(dir=self.root))
        source, other = work / "input.wav", work / "reference.wav"
        a = [-.75] * origin + reference + [.5] * 11
        b = [.625] * start + signal + [-.5] * 7
        flags = []
        channel, reference_channel = "mix", "mix"
        if routed:
            source.write_bytes(pcm([[.125] * len(b), b]))
            other.write_bytes(ieee([[-.5] * len(a), a], 64, 3)[0])
            channel, reference_channel = "2", "FR"
            flags += ["--allow-float", "--channel", 2, "--reference-channel", "fR"]
        elif floating:
            source.write_bytes(ieee([b], 64)[0])
            other.write_bytes(ieee([a], 64)[0])
            flags += ["--allow-float"]
        else:
            source.write_bytes(pcm([b]))
            other.write_bytes(pcm([a]))
        flags += ["--start-sample", start, "--end-sample", start + len(signal), "--reference", other]
        if ref_start is not None:
            flags += ["--reference-start", ref_start]
        if limit is not None:
            flags += ["--check-error", limit]
        goal = expected(reference, signal, 0. if limit is None else float(limit))
        goal.update(start_sample=start, reference_start_sample=origin, channel=channel,
                    reference_channel=reference_channel, sample_rate_hz=RATE, version=self.version)
        code = 3 if limit is not None and not goal["within_limit"] else 0

        def run(name, *options):
            path = work / name
            cmd = [BINARY, source, "--quiet", *flags, "--compare-summary", path, *options]
            proc = subprocess.run(list(map(str, cmd)), cwd=work, capture_output=True, timeout=20)
            self.assertEqual(proc.returncode, code, f"{proc.args!r}\n{proc.stderr!r}")
            return path.read_bytes()

        payload = run("standalone.json")
        doc = json.loads(payload.decode("utf-8"), object_pairs_hook=unique_keys)
        self.assertEqual(set(doc), set(goal))
        for field, value in goal.items():
            self.verify(field, doc[field], value)

        # The report covers each original sample exactly once, regardless
        # of overlapping frames, the selected band or an incomplete tail.
        overlapping = run("overlap.json", "--fft", 128, "--window", 64, "--hop", 23,
                          "--max-lag", 5, "--min-hz", 700, "--max-hz", 3550,
                          "--compare-frames", "overlap.csv", "--difference-audio", "error.wav")
        self.assertEqual(payload, overlapping)
        _, rows = table(work / "overlap.csv")
        self.assertEqual(len(rows), 1 + max(0, (len(signal) - 64) // 23))
        d = [(x - y) / 2 for x, y in zip(signal, reference)]
        self.assertEqual((work / "error.wav").read_bytes()[58:], struct.pack(f"<{len(d)}d", *d))
        m = 1 << max(4, (len(signal) - 1).bit_length())
        single = run("one.json", "--fft", m, "--hop", m, "--max-lag", 2,
                     "--compare-frames", "one.csv")
        self.assertEqual(payload, single)
        frame, = table(work / "one.csv")[1]
        for key in FRAME_FIELDS:
            value = frame[key]
            parsed = None if not value else (int(value) if key == "peak_offset" else float(value))
            self.verify(key, parsed, goal[key])
        return doc, rows

    def test_adjacent_limits_and_first_absolute_tie(self):
        reference = [.125] * 84
        signal = reference.copy()
        signal[3] += .125
        signal[9] -= .25
        signal[51] += .25
        signal[80] -= .0625
        for limit, count in ((None, 4), (0, 4), (math.nextafter(.25, 0), 2),
                             (.25, 0), (math.nextafter(.25, 1), 0)):
            with self.subTest(limit=limit):
                doc, _ = self.check(reference, signal, limit=limit, ref_start=37)
                self.assertEqual(doc["peak_offset"], 9)
                self.assertEqual(doc["exceeded_samples"], count)
                self.assertEqual(doc["changed_samples"], 4)

    def test_adjacent_binary64_errors_and_signed_mean(self):
        x = [.25, math.nextafter(.25, 0), -math.nextafter(.25, 1), .25]
        doc, _ = self.check([0.] * 4, x, limit=.25, floating=True)
        self.assertEqual(doc["first_exceeded_offset"], 2)
        self.assertEqual(doc["last_exceeded_offset"], 2)
        self.assertEqual(doc["difference_peak"], math.nextafter(.25, 1))

    def test_exact_limit_when_subtraction_rounds_to_one(self):
        # The seven differences after the first sample include exactly
        # +/-1, both sides of that limit, and one smaller difference.
        for tiny in (2.**-60, math.ulp(0.)):
            with self.subTest(tiny=tiny):
                reference = [.375, -tiny, tiny, 0., tiny, -tiny, 0., -.125]
                signal = [.75, 1., 1., 1., -1., -1., -1., .125]
                doc, _ = self.check(reference, signal, limit=1., floating=True)
                self.assertEqual(doc["difference_peak"], 1.)
                self.assertFalse(doc["within_limit"])
                self.assertEqual(doc["exceeded_samples"], 2)
                self.assertEqual(doc["first_exceeded_offset"], 1)
                self.assertEqual(doc["last_exceeded_offset"], 4)

    def test_identity_silence_and_zero_operands(self):
        tone = [.375, .25, -.5, -.125] * 27
        silence = [0.] * len(tone)
        for a, b in ((tone, tone), (silence, silence), (tone, silence), (silence, tone),
                     ([.25], [.25]), ([.25] * 43, [-.25] * 43)):
            with self.subTest(length=len(a), first=(a[0], b[0])):
                self.check(a, b, limit=0)

    def test_reference_and_input_independent_channels(self):
        rng = random.Random(773)
        a, b = [[rng.randrange(-23000, 23000) / 32768 for _ in range(219)] for _ in range(2)]
        self.check(a, b, routed=True, ref_start=0, start=23, limit=.25)

    def test_translated_high_dc_and_tiny_binary64_errors(self):
        rng = random.Random(42218)
        u = [rng.randrange(-9, 10) for _ in range(191)]
        v = [3 * s + rng.randrange(-4, 5) for s in u]
        a, b = [s * 2**-38 for s in u], [s * 2**-38 for s in v]
        baseline, _ = self.check(a, b, floating=True)
        moved, _ = self.check([.75 + s for s in a], [-.625 + s for s in b], floating=True)
        self.assertAlmostEqual(moved["correlation"], baseline["correlation"], delta=1e-10)
        strong = [s / 16 for s in u]
        eps = 2**-45
        changed = [s + eps * (i % 4 - 2) for i, s in enumerate(strong)]
        tiny, _ = self.check(strong, changed, limit=eps, floating=True, ref_start=59)
        self.assertEqual(tiny["difference_peak"], 2 * eps)
        self.assertGreater(tiny["signal_error_db"], 250)

    def test_exceedances_only_in_unframed_recording_tail(self):
        n = 64 + 365 * 23 + 7
        a = [(i % 151 - 75) / 256 for i in range(n)]
        b = a.copy()
        b[-6] += .125
        b[-1] -= .25
        doc, rows = self.check(a, b, limit=.125, start=31, ref_start=7)
        self.assertTrue(all(float(r["difference_peak"]) == 0 for r in rows))
        self.assertEqual(doc["first_exceeded_offset"], n - 1)
        self.assertEqual(doc["peak_offset"], n - 1)
        self.assertEqual(doc["changed_samples"], 2)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
