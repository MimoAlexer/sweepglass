"""Verify spectral reassignment by direct quadrature and analytic signals."""

from collections import Counter
import csv
from functools import lru_cache
import math
from pathlib import Path
import random
import struct
import subprocess
import sys
import tempfile
import unittest
import wave


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
EXTRA = ["reassigned_offset_samples", "reassigned_time_s", "reassigned_hz"]


@lru_cache(maxsize=None)
def basis(n):
    values = [complex(math.cos(math.tau * j / n), -math.sin(math.tau * j / n))
              for j in range(n)]
    values[::n // 4] = [1, -1j, -1, 1j]
    return values


def projection(frame, start, m, n, k, rate, minimum):
    """The uncentered first moment gives the offset directly in samples."""
    terms, moments, derivatives = [], [], []
    for j, value in enumerate(frame):
        a = math.pi * j / m
        v = value * basis(n)[j * k % n]
        terms.append(v * math.sin(a)**2)
        moments.append(j * terms[-1])
        derivatives.append(v * math.sin(a) * math.cos(a) * math.tau / m)

    def total(values):
        return complex(math.fsum(z.real for z in values), math.fsum(z.imag for z in values))

    x = total(terms)
    gain = 1 if k in (0, n // 2) else 2
    amplitude = gain * abs(x) / (32768 * m / 2)
    if not amplitude or amplitude < minimum:
        return "level", None
    u = (total(moments) / x).real
    cycles = k / n - (total(derivatives) / x).imag / math.tau
    if not 0 <= u < len(frame):
        return "time", None
    if not -1e-10 <= cycles <= .5 + 1e-10:
        return "frequency", None
    return "valid", (u, (start + u) / rate, min(.5, max(0., cycles)) * rate)


def read(path):
    with path.open(encoding="ascii", newline="") as stream:
        rows = csv.DictReader(stream)
        return rows.fieldnames, list(rows)


class ReassignmentTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="sweepglass reassignment ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "selected signal.wav"

    def check(self, samples, *, m=32, n=64, hop=9, rate=8192, start=7, band=None,
              floor=-65, optional=False):
        end = start + len(samples)
        full = [32000] * start + samples + [-32000] * m
        with wave.open(str(self.source), "wb") as file:
            file.setparams((1, 2, rate, len(full), "NONE", "pcm"))
            file.writeframes(struct.pack(f"<{len(full)}h", *full))
        base = [BINARY, self.source, "--force", "--quiet", "--fft", n, "--window", m,
                "--hop", hop, "--start-sample", start, "--end-sample", end, "--floor-db", floor]
        if band:
            base.extend(["--min-hz", band[0] * rate / n, "--max-hz", band[1] * rate / n])
        if optional:
            base.append("--phase")
        spectrum, peaks = self.root / "bins.csv", self.root / "peaks.csv"
        bin_args = ("--spectrum", spectrum)
        peak_args = ("--peaks", peaks) + (("--refine", "--prominence-db", 0) if optional else ())

        def run(*args):
            result = subprocess.run(list(map(str, [*base, *args])), cwd=self.root,
                                    timeout=20, capture_output=True)
            self.assertEqual(result.returncode, 0, f"{result.args!r}\n{result.stderr!r}")

        run(*bin_args, *peak_args)
        plain = [read(path) for path in (spectrum, peaks)]
        run("--reassign", *bin_args, *peak_args)
        exported = []
        for path, args, (fields, old) in zip((spectrum, peaks), (bin_args, peak_args), plain):
            header, rows = read(path)
            self.assertEqual(header, fields + EXTRA)
            self.assertEqual(len(old), len(rows))
            for before, after in zip(old, rows):
                self.assertEqual(before, {k: after[k] for k in fields})
            data = path.read_bytes()
            run(*args, "--reassign")
            self.assertEqual(data, path.read_bytes())
            exported.append(rows)

        bins, found = exported
        first, last = band or (0, n // 2)
        frames = 1 + max(0, (len(samples) - m) // hop)
        self.assertEqual(len(bins), frames * (last - first + 1))
        projections = {}
        reasons = Counter()
        for row in bins:
            frame, k = int(row["frame"]), int(row["bin"])
            offset = frame * hop
            self.assertEqual(int(row["start_sample"]), start + offset)
            reason, expected = projection(samples[offset:offset + m], start + offset, m, n,
                                          k, rate, 10**(floor / 20))
            reasons[reason] += 1
            values = tuple(row[field] for field in EXTRA)
            projections[frame, k] = values
            if expected is None:
                self.assertEqual(values, ("", "", ""), (frame, k, reason))
            else:
                for field, value, goal, limit in zip(EXTRA, values, expected, (2e-8, 1e-11, 2e-6)):
                    self.assertNotEqual(value, "", (frame, k, field, goal))
                    self.assertAlmostEqual(float(value), goal, delta=limit, msg=(frame, k, field))
        for row in found:
            key = int(row["frame"]), int(row["bin"])
            self.assertEqual(tuple(row[k] for k in EXTRA), projections[key])
        return bins, found, reasons

    def test_direct_random_overlap_and_out_of_range_coordinates(self):
        rng = random.Random(51280)
        signal = [rng.randrange(-26000, 26000) for _ in range(211)]
        _, _, reasons = self.check(signal, rate=11003, m=32, n=64, hop=9, floor=-43, optional=True)
        for kind in ("time", "frequency", "valid", "level"):
            self.assertGreater(reasons[kind], 0, reasons)
        self.check(signal, m=16, n=16, hop=5, floor=-28)
        self.check(signal[:11], m=32, n=128, hop=11, floor=-72, start=43)

    def test_exact_impulse_location_across_frames_and_partial_clip(self):
        for size, where in ((83, 36), (11, 10)):
            with self.subTest(length=size):
                x = [0] * size
                x[where] = -24576
                rows, _, reasons = self.check(x, m=32, n=128, hop=5, start=19, floor=-110)
                self.assertGreater(reasons["valid"], 0)
                for row in rows:
                    j = where - 5 * int(row["frame"])
                    if 0 < j < 32:
                        self.assertAlmostEqual(float(row[EXTRA[0]]), j, delta=1e-10)
                        self.assertAlmostEqual(float(row[EXTRA[1]]), (19 + where) / 8192, delta=1e-13)
                        self.assertAlmostEqual(float(row[EXTRA[2]]), float(row["frequency_hz"]),
                                               delta=1e-8)
                    else:
                        self.assertEqual(row[EXTRA[0]], "")

    def test_on_axis_endpoint_tones_and_one_sided_floor(self):
        for tone, k, hz in (([8192] * 32, 1, 0), ([8192, -8192] * 16, 15, 4096)):
            rows, _, _ = self.check(tone, m=32, n=32)
            self.assertAlmostEqual(float(rows[k][EXTRA[2]]), hz, delta=1e-8)
        # Centered impulse. Amplitude 1/16 at DC/Nyquist, 1/8 in the interior.
        rows, _, reasons = self.check([0] * 8 + [16384] + [0] * 7,
                                      m=16, n=16, hop=8, floor=-20)
        self.assertEqual(reasons, {"level": 2, "valid": 7})
        self.assertEqual([int(r["bin"]) for r in rows if not r[EXTRA[2]]], [0, 8])
        self.check([0] * 87, floor=-240)

    def test_reassigned_tone_can_leave_source_bin_crop(self):
        rate, m, k = 8192, 256, 29
        hz = rate * (k + .321) / m
        x = [round(22000 * math.cos(.52 + math.tau * hz * i / rate)) for i in range(551)]
        rows, peaks, _ = self.check(x, m=m, n=m, rate=rate, hop=47,
                                    band=(k, k), start=51, optional=True)
        self.assertEqual(len(rows), len(peaks))
        for row in rows:
            self.assertGreater(float(row[EXTRA[2]]), float(row["frequency_hz"]) + 10)
            self.assertAlmostEqual(float(row[EXTRA[2]]), hz, delta=.05)

    def test_swept_tone_at_reassigned_time(self):
        rate, initial, slope = 8192, 700, 6400
        x = [round(21000 * math.cos(.23 + math.tau * (initial * t + .5 * slope * t * t)))
             for t in (j / rate for j in range(841))]
        _, peaks, _ = self.check(x, m=128, n=256, hop=23, start=37, rate=rate,
                                 floor=-33, optional=True)
        ridges = [r for r in peaks if int(r["rank"]) == 1]
        self.assertEqual(len(ridges), 1 + (len(x) - 128) // 23)
        for row in ridges:
            t = float(row[EXTRA[1]]) - 37 / rate
            self.assertAlmostEqual(float(row[EXTRA[2]]), initial + slope * t, delta=.1)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
