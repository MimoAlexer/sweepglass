"""Brute-force spectral prominence and greedy spacing against uncapped CSV peaks."""

from collections import Counter
import csv
from fractions import Fraction
import math
from pathlib import Path
import random
import re
import struct
import subprocess
import sys
import tempfile
import unittest
import wave
import xml.etree.ElementTree as ET


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
BASE = "frame,start_sample,time_s,bin,frequency_hz,amplitude,dbfs,rank".split(",")
ESTIMATES = ["estimated_hz", "estimated_amplitude", "estimated_dbfs"]
PHASE = ["phase_rad", "instant_hz"]
TRACKS = BASE + "track_id,point,gap,track_hz,track_amplitude,source".split(",")


def read(path, expected=None):
    with path.open(encoding="ascii", newline="") as stream:
        rows = csv.DictReader(stream)
        if expected is not None and rows.fieldnames != expected:
            raise AssertionError(rows.fieldnames)
        return list(rows)


def prominence(values, k):
    """Walk each side independently. Equal heights never stop the walk."""
    height = values[k]
    minima = []
    for direction in (-1, 1):
        j = k + direction
        if not 0 <= j < len(values):
            continue
        floor = height
        while 0 <= j < len(values) and values[j] <= height:
            floor = min(floor, values[j])
            j += direction
        minima.append(floor)
    base = max(minima)
    return math.inf if base == 0 else 20 * math.log10(height / base)


def tones(*components, n=128):
    return [round(32768 * math.fsum(a * math.cos(math.tau * k * i / n + phase)
                                   for k, a, phase in components)) for i in range(n)]


def shoulders():
    # Bin 10 has a shallow valley separating it from the taller bin 8.
    return tones((8, .31, 0), (10, .23, math.pi / 2), (14, .18, 0),
                 (29, .12, math.pi / 4), (50, .07, 0))


class PeakFilterTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="sweepglass contrast ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / "signal.wav"

    def invoke(self, *args):
        cmd = [BINARY, self.source, "--quiet", "--force", *self.grid, *args]
        proc = subprocess.run(list(map(str, cmd)), cwd=self.root, capture_output=True, timeout=30)
        self.assertEqual(proc.returncode, 0, f"{proc.args!r}\n{proc.stderr!r}")

    def fixture(self, samples, n=128, m=None, hop=None, rate=8192, refine=False, phase=False):
        m = m or n
        self.n, self.rate = n, rate
        self.grid = ("--fft", n, "--window", m, "--hop", hop or m)
        self.extra = (["--refine"] if refine else []) + (["--phase"] if phase else [])
        self.keys = BASE + (ESTIMATES if refine else []) + (PHASE if phase else [])
        with wave.open(str(self.source), "wb") as file:
            file.setparams((1, 2, rate, len(samples), "NONE", "not compressed"))
            file.writeframes(struct.pack(f"<{len(samples)}h", *samples))
        self.invoke("--peaks", "unfiltered.csv", "--spectrum", "all.csv",
                    "--top", 32769, "--floor-db", -240, *self.extra)
        self.spectra = {}
        for row in read(self.root / "all.csv"):
            values = self.spectra.setdefault(int(row["frame"]), [])
            self.assertEqual(int(row["bin"]), len(values))
            values.append(float(row["amplitude"]))
        self.candidates = {frame: [] for frame in self.spectra}
        for row in read(self.root / "unfiltered.csv", self.keys):
            values = self.spectra[int(row["frame"])]
            k = int(row["bin"])
            self.assertEqual(len(values), n // 2 + 1)
            self.assertEqual(float(row["amplitude"]), values[k])
            self.candidates[int(row["frame"])].append((row, prominence(values, k)))

    def options(self, *, threshold=None, spacing=None, top=8, floor=-60, first=0, last=None):
        args = ["--top", top, "--floor-db", floor]
        if first:
            args.extend(["--min-hz", first * self.rate / self.n])
        if last is not None:
            args.extend(["--max-hz", last * self.rate / self.n])
        if threshold is not None:
            args.extend(["--prominence-db", threshold])
        if spacing is not None:
            args.extend(["--peak-spacing-hz", spacing])
        return args

    def check(self, *, threshold=None, spacing=None, top=8, floor=-60, first=0, last=None):
        args = self.options(threshold=threshold, spacing=spacing, top=top, floor=floor,
                            first=first, last=last)
        self.invoke(*args, "--peaks", "selected.csv", *self.extra)
        header = self.keys + (["prominence_db"] if threshold is not None else [])
        actual = read(self.root / "selected.csv", header)
        result = []
        separation = Fraction(str(spacing or 0)) * self.n
        for candidates in self.candidates.values():
            chosen = []
            for row, contrast in sorted(candidates, key=lambda p: (-float(p[0]["amplitude"]),
                                                                   int(p[0]["bin"]))):
                k = int(row["bin"])
                if k < first or (last is not None and k > last):
                    continue
                if float(row["amplitude"]) < 10**(floor / 20):
                    continue
                if threshold is not None and contrast < threshold:
                    continue
                if any(abs(k - other) * self.rate < separation for other in chosen):
                    continue
                chosen.append(k)
                result.append((dict(row, rank=str(len(chosen))), contrast))
                if len(chosen) == top:
                    break
        self.assertEqual(len(actual), len(result))
        for row, (expected, contrast) in zip(actual, result):
            self.assertEqual({key: row[key] for key in self.keys}, expected)
            if threshold is not None:
                self.assertTrue(math.isclose(float(row["prominence_db"]), contrast, abs_tol=1e-9,
                                             rel_tol=1e-10), (row, contrast))
        return actual

    def test_overlapping_random_frames_and_padded_grid(self):
        rng = random.Random(885)
        x = [rng.randrange(-27000, 27000) for _ in range(231)]
        for m, n, hop in ((64, 64, 19), (64, 256, 11)):
            with self.subTest(window=m, fft=n):
                self.fixture(x, n=n, m=m, hop=hop, rate=11025, phase=True, refine=True)
                self.check(threshold=0, top=32, floor=-90)
                self.check(threshold=7.25, spacing=493.25, top=4, floor=-30,
                           first=3, last=n // 2 - 2)
                self.check(threshold=19, top=3, first=5, last=n // 2)
                self.check(spacing=200.125, top=6, first=1)
                self.check(spacing=0, top=7)
                self.check(threshold=3, spacing=5512.5, top=4)

    def test_cropped_peak_uses_full_spectrum_below_display_floor(self):
        self.fixture(shoulders())
        # The higher bin 8 is cropped out. The valley at bin 9 is below
        # -13.5 dBFS. Neither restriction changes the base for bin 10.
        row, = self.check(threshold=0, first=10, last=10, floor=-13.5)
        self.assertAlmostEqual(float(row["prominence_db"]), 1.52336, delta=0.001)
        self.assertEqual(self.check(threshold=2, first=10, last=10, floor=-13.5), [])
        self.assertEqual(self.check(threshold=0, first=9, last=9), [])

    def test_prominence_before_spacing_and_top(self):
        self.fixture(shoulders())
        # Once the weakly prominent bin 10 is removed, bin 14 is eligible.
        # The stronger bin 8 is outside the crop and cannot suppress 10.
        for threshold, expected in [(0, [10, 29]), (4, [14, 29])]:
            with self.subTest(threshold=threshold):
                rows = self.check(threshold=threshold, first=10, last=52, spacing=320, top=2)
                self.assertEqual([int(row["bin"]) for row in rows], expected)

    def test_exact_spacing_and_strongest_first_backfill(self):
        self.fixture(tones((8, .25, 0), (15, .21, 0), (22, .17, 0), (29, .14, 0), (48, .1, 0)))
        # Seven bins at Fs/N = 64 Hz. At a slightly larger spacing the
        # suppressed bins must neither consume --top nor block later bins.
        for spacing, expected in ((448, [8, 15, 22]), (448.000001, [8, 22, 48])):
            with self.subTest(spacing=spacing):
                rows = self.check(spacing=spacing, top=3, floor=-30)
                self.assertEqual([int(row["bin"]) for row in rows], expected)

    def test_plateau_exact_prominence_threshold_and_silence(self):
        self.fixture([0] * 64 + [16384] + [0] * 63 + [0] * 128)
        # The center impulse has identical interior amplitudes, twice
        # the amplitude at either endpoint. The second frame is silent.
        row, = self.check(threshold=0, floor=-90)
        self.assertEqual(int(row["bin"]), 1)
        threshold = float(row["prominence_db"])
        self.assertAlmostEqual(threshold, 20 * math.log10(2), delta=1e-12)
        for cutoff, keep in ((threshold, True), (math.nextafter(threshold, math.inf), False)):
            with self.subTest(cutoff=cutoff):
                self.invoke("--peaks", "exact.csv", "--prominence-db", repr(cutoff))
                self.assertEqual(read(self.root / "exact.csv"), [row] if keep else [])

    def test_equal_peaks_lower_bin_priority_and_zero_base(self):
        self.fixture(([14000] + [0] * 7) * 16)
        # The comb has exact interior ties. Exclude the near-equal
        # endpoint shoulders so their FFT rounding cannot affect ordering.
        rows = self.check(first=8, last=56, threshold=240, spacing=17 * 64, top=2)
        self.assertEqual([int(row["bin"]) for row in rows], [16, 48])
        self.assertTrue(all(float(row["prominence_db"]) == math.inf for row in rows))

    def test_endpoint_bases_use_the_only_available_side(self):
        rng = random.Random(115)
        x = []
        for j in range(128):
            c = math.cos(math.tau * j / 128)
            level = .45 + .25 * c + (-1)**j * (.18 + .06 * c)
            x.append(round(32768 * level) + rng.randrange(-80, 80))
        self.fixture(x)
        for k in (0, 64):
            with self.subTest(k=k):
                row, = self.check(threshold=0, first=k, last=k)
                self.assertTrue(50 < float(row["prominence_db"]) < 100)

    def test_refined_estimates_do_not_change_center_spacing(self):
        for k, l, spacing, count in [(12.35, 24.65, 13 * 64, 2), (12.65, 25.35, 12.5 * 64, 1)]:
            with self.subTest(first=k, second=l):
                self.fixture(tones((k, .45, 0), (l, .30, .4), n=256),
                             n=256, rate=16384, refine=True, phase=True)
                a, b = self.check(threshold=2, floor=-30)
                distance = abs(float(a["estimated_hz"]) - float(b["estimated_hz"]))
                self.assertEqual(distance < spacing, count == 2)
                selected = self.check(threshold=2, spacing=spacing, floor=-30)
                self.assertEqual(len(selected), count)

    def test_tracks_and_overlay_follow_the_same_filtered_ranks(self):
        self.fixture(shoulders() * 6, refine=True, phase=True)
        settings = dict(threshold=4, first=10, last=52, spacing=16 * 64, top=5)
        peaks = self.check(**settings)
        self.assertEqual([int(p["bin"]) for p in peaks], [14, 50] * 6)
        args = self.options(**settings)
        self.invoke("--tracks", "selected-tracks.csv", *args)
        track_file = self.root / "selected-tracks.csv"
        before = track_file.read_bytes()
        tracks = read(track_file, TRACKS)
        self.assertEqual([{k: t[k] for k in BASE} for t in tracks],
                         [{k: p[k] for k in BASE} for p in peaks])
        chart = self.root / "filtered.svg"
        overlay = ("--plot", chart, "--overlay-tracks", 6)
        self.invoke(*overlay, *args)
        plot = chart.read_bytes()
        self.invoke(*overlay, *args, "--tracks", track_file, "--peaks", "both.csv", *self.extra)
        self.assertEqual(before, track_file.read_bytes())
        self.assertEqual(plot, chart.read_bytes())
        self.assertEqual(read(self.root / "both.csv", self.keys + ["prominence_db"]), peaks)
        paths = {p.get("data-track-id"): p for p in ET.fromstring(plot).iter() if p.get("data-track-id")}
        counts = Counter(t["track_id"] for t in tracks)
        self.assertEqual({key: int(path.get("data-hits")) for key, path in paths.items()}, counts)
        for key, path in paths.items():
            first = next(t for t in tracks if t["track_id"] == key)
            center = float(first["track_hz"]) * self.n / self.rate
            y = 702 - 552 * (center - 10 + 0.5) / 43
            match = re.match(r"M\s*[-+.\d]+[,\s]+([-+.\d]+)", path.get("d"))
            self.assertIsNotNone(match)
            self.assertAlmostEqual(float(match.group(1)), y, delta=1e-5)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
