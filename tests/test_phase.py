"""Compare phase and instantaneous frequency with direct complex projections."""

import cmath
import csv
from functools import lru_cache
import math
from pathlib import Path
import random
import subprocess
import sys
import tempfile
import unittest
import wave


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
BASE = "frame,start_sample,time_s,bin,frequency_hz,amplitude,dbfs".split(",")
ESTIMATES = ["estimated_hz", "estimated_amplitude", "estimated_dbfs"]
EXTRA = ["phase_rad", "instant_hz"]


@lru_cache(maxsize=None)
def basis(n):
    roots = [cmath.exp(-1j * math.tau * k / n) for k in range(n)]
    roots[::n // 4] = [1, -1j, -1, 1j]
    return roots


def coefficients(samples, m, n):
    """Frame-start DFT. Window gain and PCM scale are common to all bins."""
    values = [x * math.sin(math.pi * j / m)**2 for j, x in enumerate(samples)]
    roots = basis(n)
    result = []
    for k in range(n // 2 + 1):
        terms = [x * roots[(j * k) % n] for j, x in enumerate(values)]
        value = complex(math.fsum(t.real for t in terms), math.fsum(t.imag for t in terms))
        result.append(value if k in (0, n // 2) else 2 * value)
    cutoff = max(map(abs, result)) * (256 * sys.float_info.epsilon)
    return [v if abs(v) > cutoff else None for v in result]


def instantaneous(previous, current, k, n, hop, rate):
    if previous is None or current is None or k in (0, n // 2):
        return None
    # Remove the expected advance directly on the unit circle. This avoids
    # subtracting independently wrapped phase angles or large cycle counts.
    z = current * previous.conjugate() * basis(n)[(k * hop) % n]
    residual = cmath.phase(z)
    if math.pi - abs(residual) <= 1e-12:
        return None
    value = rate * (k / n + residual / (math.tau * hop))
    return value if 0 <= value <= rate / 2 else None


def table(path, header):
    with path.open(encoding="ascii", newline="") as inp:
        reader = csv.DictReader(inp)
        if reader.fieldnames != header:
            raise AssertionError(reader.fieldnames)
        return list(reader)


class PhaseTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="sweepglass phase ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / "signal.wav"

    def invoke(self, *args):
        command = [BINARY, self.source, "--quiet", "--force", *args]
        proc = subprocess.run(list(map(str, command)), cwd=self.root, capture_output=True, timeout=30)
        self.assertEqual(proc.returncode, 0, f"{proc.args!r}\n{proc.stderr!r}")

    def exports(self, options, refine):
        bins = self.root / "all.csv"
        peaks = self.root / "peaks.csv"
        peak_keys = BASE + ["rank"] + (ESTIMATES if refine else [])
        peak_flags = ["--peaks", peaks] + (["--refine"] if refine else [])
        both = ["--spectrum", bins, *peak_flags]
        self.invoke(*options, *both)
        old_bins, old_peaks = table(bins, BASE), table(peaks, peak_keys)
        self.invoke("--phase", *options, *both)
        rows, found = table(bins, BASE + EXTRA), table(peaks, peak_keys + EXTRA)
        for before, after in ((old_bins, rows), (old_peaks, found)):
            self.assertEqual(len(before), len(after))
            for old, new in zip(before, after):
                self.assertEqual(old, {key: new[key] for key in old})
        # When a peak moves to a new bin, the previous coefficient at that
        # bin must be available even if the previous peak list omitted it.
        bin_bytes, peak_bytes = bins.read_bytes(), peaks.read_bytes()
        self.invoke(*options, "--phase", *peak_flags)
        self.assertEqual(peaks.read_bytes(), peak_bytes)
        self.invoke(*options, "--spectrum", bins, "--phase")
        self.assertEqual(bins.read_bytes(), bin_bytes)
        return rows, found

    def check(self, samples, *, m=32, n=32, hop=32, rate=8000, bits=16,
              start=0, end=None, first=0, last=None, floor=-90, top=4, refine=False):
        end = len(samples) if end is None else end
        last = n // 2 if last is None else last
        with wave.open(str(self.source), "wb") as stream:
            stream.setparams((1, bits // 8, rate, len(samples), "NONE", "not compressed"))
            stream.writeframes(b"".join(x.to_bytes(bits // 8, "little", signed=True) for x in samples))
        options = ["--fft", n, "--window", m, "--hop", hop, "--start-sample", start,
                   "--end-sample", end, "--top", top, "--floor-db", floor]
        if first or last != n // 2:
            options.extend(["--min-hz", first * rate / n, "--max-hz", last * rate / n])
        rows, peaks = self.exports(options, refine)
        starts = range(start, max(start + 1, end - m + 1), hop)
        bins = range(first, last + 1)
        self.assertEqual(len(rows), len(starts) * len(bins))
        previous = [None] * (n // 2 + 1)
        mapped = {}
        for frame, offset in enumerate(starts):
            current = coefficients(samples[offset:min(offset + m, end)], m, n)
            for k in bins:
                row = rows[frame * len(bins) + k - first]
                mapped[frame, k] = row
                self.assertEqual((int(row["frame"]), int(row["bin"])), (frame, k))
                if current[k] is None:
                    self.assertEqual(row["phase_rad"], "", row)
                else:
                    observed = float(row["phase_rad"])
                    self.assertTrue(-math.pi < observed <= math.pi, row)
                    delta = math.remainder(observed - cmath.phase(current[k]), math.tau)
                    self.assertAlmostEqual(delta, 0, delta=1e-7, msg=str(row))
                expected = instantaneous(previous[k], current[k], k, n, hop, rate)
                if expected is None:
                    self.assertEqual(row["instant_hz"], "", row)
                else:
                    self.assertAlmostEqual(float(row["instant_hz"]), expected, delta=1e-5, msg=str(row))
            previous = current
        for peak in peaks:
            row = mapped[int(peak["frame"]), int(peak["bin"])]
            self.assertEqual([peak[key] for key in EXTRA], [row[key] for key in EXTRA])
        return mapped, peaks

    def test_random_overlap_crop_and_short_zero_padding(self):
        rng = random.Random(209)
        x = [rng.randrange(-28000, 28000) for _ in range(183)]
        opts = dict(m=32, n=128, hop=9, rate=44100, start=13, end=170)
        full, _ = self.check(x, **opts)
        band, _ = self.check(x, first=11, last=39, **opts)
        self.assertEqual(band, {key: row for key, row in full.items() if 11 <= key[1] <= 39})
        short, _ = self.check(x, m=32, n=64, hop=5, start=17, end=26)
        self.assertTrue(all(row["instant_hz"] == "" for row in short.values()))
        self.assertTrue(all(row["phase_rad"] for row in short.values()))

    def test_off_bin_tone_phase_and_estimate_columns(self):
        rate, n, hop, start = 8192, 256, 49, 11
        tone_bin, k = 47.3125, 47
        frequency = rate * tone_bin / n
        for phase in (-2.37, 0.1, 2.72):
            with self.subTest(phase=phase):
                x = [round(6000000 * math.cos(math.tau * tone_bin * j / n + phase))
                     for j in range(start + n + 8 * hop + 3)]
                _, peaks = self.check(x, m=n, n=n, hop=hop, start=start, rate=rate, bits=24,
                                      first=46, last=48, top=1, refine=True)
                self.assertEqual(len(peaks), 9)
                for i, row in enumerate(peaks):
                    self.assertEqual(int(row["bin"]), k)
                    self.assertTrue(row["estimated_hz"])
                    # Periodic Hann is centered at N/2. The detuning produces
                    # a pi times fractional-bin phase term at the DFT origin.
                    expected = phase + math.tau * tone_bin * (start + i * hop) / n
                    expected += math.pi * (tone_bin - k)
                    difference = math.remainder(float(row["phase_rad"]) - expected, math.tau)
                    self.assertAlmostEqual(difference, 0, delta=1e-6)
                    if i:
                        self.assertAlmostEqual(float(row["instant_hz"]), frequency, delta=2e-5)

    def test_linear_chirps_at_interframe_midpoint_even_when_peak_changes_bin(self):
        rate, m, n, hop = 8192, 256, 512, 32
        for f0, slope in ((1010, 900), (1160, -900)):
            with self.subTest(slope=slope):
                times = [j / rate for j in range(m + 20 * hop)]
                x = [round(6000000 * math.cos(math.tau * (f0*t + 0.5*slope*t*t) + 0.3))
                     for t in times]
                _, peaks = self.check(x, m=m, n=n, hop=hop, rate=rate, bits=24,
                                      first=60, last=76, top=1)
                self.assertEqual(len(peaks), 21)
                self.assertGreaterEqual(len({row["bin"] for row in peaks}), 5)
                for i, row in enumerate(peaks[1:], 1):
                    midpoint = (m / 2 + (i - 0.5) * hop) / rate
                    self.assertAlmostEqual(float(row["instant_hz"]), f0 + slope * midpoint, delta=0.3)

    def test_reversal_silence_and_recovery(self):
        tone = [12000, 0, -12000, 0] * 8
        flipped = [-x for x in tone]
        samples = tone + flipped + flipped + [0] * 32 + tone + tone
        rows, peaks = self.check(samples, first=8, last=8, top=1)
        self.assertEqual([int(row["frame"]) for row in peaks], [0, 1, 2, 4, 5])
        for i in (0, 1, 3, 4):
            self.assertEqual(rows[i, 8]["instant_hz"], "")
        for i in (2, 5):
            self.assertAlmostEqual(float(rows[i, 8]["instant_hz"]), 2000, delta=1e-10)
        self.assertEqual(rows[3, 8]["phase_rad"], "")

    def test_negative_real_endpoints_and_dc_neighbor(self):
        x = [-16000] * 64 + [16000] * 64 + [-16000, 16000] * 32
        rows, _ = self.check(x)
        for frame, k in ((0, 0), (2, 1), (4, 16)):
            self.assertAlmostEqual(float(rows[frame, k]["phase_rad"]), math.pi, delta=1e-14)
        for i in range(6):
            for k in (0, 16):
                self.assertEqual(rows[i, k]["instant_hz"], "")

    def test_out_of_range_frequency_is_not_clamped(self):
        # With hop 4 the first and second impulses each belong to only one
        # of two frames. Their phases imply a shift of 1.25*k bins for equal
        # signs and 1.25*k - 4 for opposite signs, beyond the valid edges.
        for sign, outside, inside in ((1, 15, 12), (-1, 1, 4)):
            with self.subTest(sign=sign):
                x = [0] * 36
                x[2], x[33] = 12000, sign * 12000
                rows, _ = self.check(x, hop=4)
                self.assertTrue(rows[1, outside]["phase_rad"])
                self.assertEqual(rows[1, outside]["instant_hz"], "")
                self.assertTrue(rows[1, inside]["instant_hz"])

    def test_whole_frame_resolution_and_no_spectrum_display_floor(self):
        # At bin 1 the tiny impulse by itself has perfectly well-defined
        # phase. Beside a strong out-of-band tone it falls below resolution.
        tiny = [0, 1] + [0] * 126
        strong = [1 << 30, 0, -(1 << 30), 0] * 32
        strong[1] += 1
        rows, peaks = self.check(strong + tiny * 2, bits=32, m=128, n=128, hop=128,
                                 first=1, last=1, floor=-1)
        self.assertEqual(peaks, [])
        self.assertEqual(rows[0, 1]["phase_rad"], "")
        self.assertEqual(rows[1, 1]["instant_hz"], "")
        for frame in (1, 2):
            self.assertLess(float(rows[frame, 1]["dbfs"]), -240)
            self.assertAlmostEqual(float(rows[frame, 1]["phase_rad"]), -math.tau / 128, delta=1e-10)
        self.assertAlmostEqual(float(rows[2, 1]["instant_hz"]), 8000 / 128, delta=1e-10)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
