"""Exact sample-level error ranges, labels and comparison exit status."""

import csv
from fractions import Fraction
import io
import json
import math
from pathlib import Path
import random
import struct
import subprocess
import sys
import tempfile
import unittest
import wave

if __package__:
    from .test_float_oracle import RATE, ieee
else:
    from test_float_oracle import RATE, ieee


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
FIELDS = ("range_id,start_sample,end_sample_exclusive,reference_start_sample,"
          "reference_end_sample_exclusive,start_s,end_s,span_samples,"
          "exceeded_samples,peak_sample,reference_peak_sample,difference_peak").split(",")


def seconds(sample, rate):
    ticks = (2 * sample * 10**12 + rate) // (2 * rate)
    whole, fraction = divmod(ticks, 10**12)
    return f"{whole}.{fraction:012d}"


def oracle(reference, signal, limit, gap, start, origin, rate):
    # Subtract the stored binary fractions exactly, even for differences
    # too close to one another to distinguish after a binary64 subtraction.
    errors = [abs(Fraction(x) - Fraction(r)) for x, r in zip(signal, reference)]
    hits = [i for i, error in enumerate(errors) if error > limit]
    cuts = [0] + [i for i in range(1, len(hits)) if hits[i] - hits[i - 1] > gap + 1]
    rows, labels = [], []
    for first, stop in zip(cuts, cuts[1:] + [len(hits)]):
        group = hits[first:stop]
        if not group:
            continue
        a, b, p = group[0], group[-1] + 1, max(group, key=errors.__getitem__)
        begins, ends = seconds(start + a, rate), seconds(start + b, rate)
        number = len(rows) + 1
        rows.append([number, start + a, start + b, origin + a, origin + b, begins, ends,
                     b - a, len(group), start + p, origin + p, float(errors[p])])
        labels.append(f"{begins}\t{ends}\tDifference {number}\n")
    stats = dict(samples=len(errors), changed_samples=sum(bool(v) for v in errors),
                 exceeded_samples=len(hits), first_exceeded_offset=hits[0] if hits else None,
                 last_exceeded_offset=hits[-1] if hits else None, within_limit=not hits,
                 peak_offset=errors.index(max(errors)), difference_peak=float(max(errors)),
                 error_limit=limit, start_sample=start, reference_start_sample=origin)
    return rows, "".join(labels).encode("ascii"), stats


def pcm16(path, samples, rate):
    with wave.open(str(path), "wb") as f:
        f.setparams((1, 2, rate, len(samples), "NONE", ""))
        f.writeframes(struct.pack(f"<{len(samples)}h", *(round(v * 32768) for v in samples)))


class ErrorRangeTests(unittest.TestCase):
    def check(self, a, b, *, start=13, ref_start=None, limit=None, gap=None,
              rate=RATE, mixed=False):
        self.assertEqual(len(a), len(b))
        temp = tempfile.TemporaryDirectory(prefix="sweepglass ranges ")
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        origin = start if ref_start is None else ref_start
        other = [-.5] * origin + a + [.75] * 9
        source = [.75] * start + b + [-.5] * 6
        src, ref = root / "input.wav", root / "ref.wav"
        base = [BINARY, src, "--quiet", "--reference", ref,
                "--start-sample", start, "--end-sample", start + len(b)]
        if ref_start is not None:
            base += ["--reference-start", ref_start]
        if rate == RATE:
            base += ["--allow-float", "--channel", "2"]
            src.write_bytes(ieee([[-.75] * len(source), source], 64)[0])
            if mixed:
                pcm16(ref, other, rate)
            else:
                ref.write_bytes(ieee([other, [.5] * len(other)], 64, 3)[0])
                base += ["--reference-channel", "fl"]
        else:
            pcm16(src, source, rate)
            pcm16(ref, other, rate)

        tolerance = 0. if limit is None else limit
        report = [] if limit is None else ["--error-limit", tolerance]
        bridge = [] if gap is None else ["--error-gap", gap]
        wanted, labels, stats = oracle(a, b, tolerance, gap or 0, start, origin, rate)
        checked = 0 if stats["within_limit"] else 3

        def run(*options, code=0):
            work = Path(tempfile.mkdtemp(dir=root))
            args = list(map(str, [*base, *options]))
            proc = subprocess.run(args, capture_output=True, cwd=work, timeout=20)
            self.assertEqual(proc.returncode, code, f"{args!r}\n{proc.stderr!r}")
            return {p.name: p.read_bytes() for p in work.iterdir()}

        ranges = ["--error-ranges", "ranges.csv"]
        marks = ["--error-labels", "labels.txt"]
        summary = ["--compare-summary", "summary.json"]
        grid = ["--fft", 128, "--window", 64, "--hop", 23,
                "--min-hz", 500, "--max-hz", 3000, "--compare-frames", "frames.csv"]
        combined = run(*grid, *ranges, *marks, *summary, *bridge, *report)
        records = list(csv.reader(io.StringIO(combined["ranges.csv"].decode("ascii"))))
        self.assertEqual(records[0], FIELDS)
        self.assertEqual(len(records), 1 + len(wanted))
        for row, expected in zip(records[1:], wanted):
            self.assertEqual(row[:-1], list(map(str, expected[:-1])))
            self.assertEqual(float(row[-1]), expected[-1])
        self.assertEqual(combined["labels.txt"], labels)
        doc = json.loads(combined["summary.json"])
        self.assertEqual({k: doc[k] for k in stats}, stats)
        self.assertEqual(sum(int(row[8]) for row in records[1:]), doc["exceeded_samples"])

        # Neither a different frame grid nor the status policy changes
        # the ranges. Every invocation uses fresh output paths.
        solo = run(*ranges, *bridge, *report)
        self.assertEqual(solo["ranges.csv"], combined["ranges.csv"])
        self.assertEqual(run(*marks, *bridge, *report)["labels.txt"], labels)
        enforced = run(*ranges, *marks, *summary, *bridge, "--check-error", tolerance, code=checked)
        for name in ("ranges.csv", "labels.txt", "summary.json"):
            self.assertEqual(enforced[name], combined[name])
        self.assertEqual(run(*grid)["frames.csv"], combined["frames.csv"])
        return records[1:]

    def test_gap_is_count_of_good_samples_including_equal_to_limit(self):
        n = 64 + 7 * 23 + 12
        a = [(i % 7 - 3) / 64 for i in range(n)]
        b = a.copy()
        for i in (0, 1, 3, 6, 7, 9, 12, 19, n - 3, n - 1):
            b[i] += .25 if i % 2 else -.25
        b[2] += .125
        b[-1] -= .75
        for gap, count in ((None, 8), (0, 8), (1, 5), (2, 3), (4294967295, 1)):
            with self.subTest(gap=gap):
                rows = self.check(a, b, gap=gap, limit=.125, start=27, ref_start=3, mixed=True)
                self.assertEqual(len(rows), count)
                self.assertEqual(int(rows[-1][2]), 27 + n)
                self.assertEqual(int(rows[-1][9]), 27 + n - 1)

    def test_default_threshold_empty_identity_and_single_sample(self):
        for a, b, limit, count in (([-0.], [0.], None, 0), ([-1.], [1.], 2, 0),
                                   ([.5], [.5 - 2**-51], None, 1),
                                   ([-.5] * 91, [-.25] * 91, .25, 0),
                                   ([0.] * 91, [.25] * 91, math.nextafter(.25, 0.), 1)):
            with self.subTest(size=len(a), limit=limit):
                self.assertEqual(len(self.check(a, b, limit=limit)), count)

    def test_later_larger_peak_rounds_to_same_binary64(self):
        tiny = math.ulp(0.)
        a = [0., -tiny, -2 * tiny, -tiny, 0., tiny, -tiny, tiny, 2 * tiny, -tiny, 0.]
        b = [1.] * 6 + [-1.] * 5
        for gap, peaks in ((2, [2, 8]), (3, [2])):
            with self.subTest(gap=gap):
                rows = self.check(a, b, start=0, ref_start=29, gap=gap, limit=1.)
                self.assertEqual([int(row[9]) for row in rows], peaks)
                self.assertTrue(all(float(row[11]) == 1. for row in rows))

    def test_half_picosecond_ties_on_the_input_clock(self):
        # At 8192 Hz the first sample falls exactly halfway between
        # 122070312 and 122070313 picoseconds.
        rows = self.check([0.] * 5, [.25, 0., .5, .25, 0.],
                          start=1, ref_start=0, rate=8192)
        self.assertEqual(rows[0][5], "0.000122070313")
        self.assertEqual(rows[1][6], "0.000610351563")

    def test_sparse_errors_across_blocks_with_bridged_runs_and_tail(self):
        rng = random.Random(1391)
        n = 8291
        a = [rng.randrange(-10000, 10000) / 32768 for _ in range(n)]
        b = a.copy()
        for i in rng.sample(range(8000), 75) + [8189, 8190, 8193, 8195, n - 1]:
            b[i] += rng.choice([.25, -.5, .375, 2**-40])
        b[8190] = a[8190] + .5
        b[8193] = a[8193] - .5
        b[-1] = a[-1] + .25
        rows = self.check(a, b, limit=2**-40, gap=2, start=29, ref_start=0, mixed=True)
        self.assertTrue(any(int(row[3]) <= 8190 and int(row[4]) > 8193 for row in rows))
        self.assertEqual(int(rows[-1][4]), n)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
