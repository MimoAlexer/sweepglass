"""Verify spectral change and onset timing with direct, zero-padded Hann DFTs."""

import csv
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
HEADER = ("frame,start_sample,time_s,rise,rise_dbfs,fall,fall_dbfs,"
          "change,change_dbfs,rise_bin,rise_hz").split(",")


def roots(samples, m, n, bins):
    window = [math.sin(math.pi * j / m)**2 for j in range(m)]
    energy = math.fsum(w*w for w in window)
    values = [v * w / 32768 for v, w in zip(samples, window)]
    result = []
    for k in bins:
        angles = [math.tau * ((j * k) % n) / n for j in range(len(values))]
        re = math.fsum(v * math.cos(a) for v, a in zip(values, angles))
        im = math.fsum(v * math.sin(a) for v, a in zip(values, angles))
        copies = 1 if k in (0, n // 2) else 2
        result.append(math.hypot(re, im) * math.sqrt(copies / (n * energy)))
    return result


def onsets(rises, threshold, radius):
    result = []
    for i in range(1, len(rises)):
        if rises[i] == 0 or 20 * math.log10(rises[i]) < threshold:
            continue
        nearby = range(max(1, i - radius), min(len(rises), i + radius + 1))
        if max(nearby, key=rises.__getitem__) == i:
            result.append(i)
    return result


class FluxTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="sweepglass flux ")
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.source = self.root / "fixture.wav"

    def invoke(self, *options):
        cmd = [BINARY, self.source, "--quiet", "--force", *self.grid, *options]
        out = subprocess.run(list(map(str, cmd)), cwd=self.root, capture_output=True, timeout=20)
        self.assertEqual(out.returncode, 0, f"{out.args!r}\n{out.stderr!r}")

    def read(self, filename):
        with (self.root / filename).open(encoding="ascii", newline="") as stream:
            reader = csv.DictReader(stream)
            self.assertEqual(reader.fieldnames, HEADER)
            return list(reader)

    def check(self, samples, *, m=32, n=32, hop=32, first=0, last=None,
              start=0, end=None, rate=8000, db=None, radius=None):
        end = len(samples) if end is None else end
        last = n // 2 if last is None else last
        bins = range(first, last + 1)
        starts = range(start, max(start + 1, end - m + 1), hop)
        with wave.open(str(self.source), "wb") as file:
            file.setparams((1, 2, rate, len(samples), "NONE", "not compressed"))
            file.writeframes(struct.pack(f"<{len(samples)}h", *samples))
        self.grid = ["--window", m, "--fft", n, "--hop", hop,
                     "--start-sample", start, "--end-sample", end]
        if first or last != n // 2:
            self.grid += ["--min-hz", first * rate / n, "--max-hz", last * rate / n]
        controls = []
        if db is not None:
            controls += ["--onset-db", db]
        if radius is not None:
            controls += ["--onset-radius", radius]
        self.invoke("--flux", "flux.csv")
        self.invoke("--onsets", "hits.csv", *controls)
        changes, hits = self.read("flux.csv"), self.read("hits.csv")
        self.invoke(*controls, "--onsets", "hits.csv", "--flux", "flux.csv")
        self.assertEqual(changes, self.read("flux.csv"))
        self.assertEqual(hits, self.read("hits.csv"))
        self.assertEqual(len(changes), len(starts))
        previous, rises = None, [0.0]
        for i, (offset, row) in enumerate(zip(starts, changes)):
            self.assertEqual((int(row["frame"]), int(row["start_sample"])), (i, offset))
            self.assertAlmostEqual(float(row["time_s"]), (offset + m / 2) / rate, delta=1e-12)
            current = roots(samples[offset:min(offset + m, end)], m, n, bins)
            if previous is None:
                self.assertEqual([row[key] for key in HEADER[3:]], [""] * 8)
                previous = current
                continue
            delta = [x - y for x, y in zip(current, previous)]
            previous = current
            rise = math.sqrt(math.fsum(x*x for x in delta if x > 0))
            fall = math.sqrt(math.fsum(x*x for x in delta if x < 0))
            rises.append(rise)
            for key, expected in (("rise", rise), ("fall", fall), ("change", math.hypot(rise, fall))):
                observed = float(row[key])
                self.assertGreaterEqual(observed, 0)
                self.assertAlmostEqual(observed, expected, delta=2e-13)
                level = float(row[key + "_dbfs"])
                # Check the logarithm against the actual linear estimate so
                # harmless transform noise at theoretical nulls stays harmless.
                if observed:
                    self.assertAlmostEqual(level, 20 * math.log10(observed), delta=1e-9)
                else:
                    self.assertEqual(level, -math.inf)
            if float(row["rise"]) == 0:
                self.assertEqual((row["rise_bin"], row["rise_hz"]), ("", ""))
            else:
                k = int(row["rise_bin"])
                self.assertIn(k, bins)
                self.assertAlmostEqual(delta[k - first], max(delta), delta=2e-13)
                self.assertEqual(float(row["rise_hz"]), k * rate / n)
        expected = onsets(rises, -30 if db is None else db, 2 if radius is None else radius)
        self.assertEqual(hits, [changes[i] for i in expected])
        return changes, expected

    def test_cropped_overlapping_padded_grid_and_unused_tail(self):
        rng = random.Random(308)
        x = [32767] * 13 + [rng.randrange(-28000, 28000) for _ in range(149)] + [-32768] * 37
        options = dict(m=32, n=128, hop=9, rate=44100, start=13, first=7, last=31, db=-50, radius=3)
        with_tail = self.check(x, end=166, **options)
        self.assertEqual(len(with_tail[0]), 14)
        self.assertEqual(with_tail, self.check(x, end=162, **options))

    def test_polarity_reversal_then_tone_switch(self):
        first = [16384, 0, -16384, 0] * 8
        second = [round(8192 * math.cos(math.tau * j / 8)) for j in range(32)]
        x = [0] * 32 + first + [-v for v in first] + second + second + [0] * 32
        rows, hits = self.check(x, radius=0)
        self.assertEqual(hits, [1, 3])
        self.assertEqual(float(rows[2]["change"]), 0)
        self.assertEqual([int(rows[i]["rise_bin"]) for i in hits], [8, 4])
        self.assertAlmostEqual(float(rows[3]["rise"]), 0.25 / math.sqrt(2), delta=2e-5)
        self.assertAlmostEqual(float(rows[3]["fall"]), 0.5 / math.sqrt(2), delta=2e-5)

    def test_dc_and_nyquist_each_have_one_copy(self):
        x = [0] * 32 + [16384] * 32 + [16384, -16384] * 16 + [0] * 32
        for k, frame in ((0, 1), (16, 2)):
            with self.subTest(bin=k):
                rows, hits = self.check(x, first=k, last=k)
                self.assertEqual(hits, [frame])
                self.assertAlmostEqual(float(rows[frame]["rise"]), 0.5 * math.sqrt(2 / 3), delta=1e-13)

    def test_equal_interior_increases_choose_lowest_selected_bin(self):
        x = [0] * 48 + [21000] + [0] * 15
        for first, last, chosen in ((0, 16, 1), (3, 13, 3), (11, 16, 11)):
            rows, _ = self.check(x, first=first, last=last)
            self.assertEqual(int(rows[1]["rise_bin"]), chosen)

    def test_neighborhood_clipping_and_earlier_equal_rises(self):
        levels = [0, 8192, 0, 8192, 0, 4096, 0, 16384, 0, 16384, 0, 0, 512, 0, 8192]
        x = [v for v in levels for _ in range(32)]
        for radius, db, expected in ((None, None, [1, 7, 14]), (4096, -240, [7]),
                                     (0, None, [1, 3, 5, 7, 9, 14]),
                                     (1, -240, [1, 3, 5, 7, 9, 12, 14])):
            with self.subTest(radius=radius, threshold=db):
                self.assertEqual(self.check(x, radius=radius, db=db)[1], expected)

    def test_inclusive_threshold_round_trip(self):
        rows, _ = self.check([0] * 32 + [6150] * 32, db=-240)
        threshold = float(rows[1]["rise_dbfs"])
        for value, accepted in ((threshold, True), (math.nextafter(threshold, math.inf), False)):
            self.invoke("--onsets", "hits.csv", "--onset-db", repr(value))
            self.assertEqual(self.read("hits.csv"), rows[1:] if accepted else [])

    def test_silence_and_single_frame_clips(self):
        rows, hits = self.check([0] * 137, hop=7, db=-240)
        self.assertEqual(hits, [])
        self.assertTrue(all(float(row["change"]) == 0 for row in rows[1:]))
        for length in (1, 9, 64):
            with self.subTest(length=length):
                rows, hits = self.check([17000] * 120, start=7, end=7 + length, m=64, n=256, hop=11)
                self.assertEqual((len(rows), hits), (1, []))


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
