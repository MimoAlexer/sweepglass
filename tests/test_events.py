"""Independent event reference using a direct DFT and Hann time-domain energy."""

import csv
import math
from pathlib import Path
import random
import subprocess
import sys
import tempfile
import unittest

if __package__:
    from .test_cli import fmt, pcm, read_csv, wav
else:
    from test_cli import fmt, pcm, read_csv, wav


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
HEADER = ("event_id,first_frame,last_frame,active_frames,start_sample,end_sample_exclusive,"
          "start_s,end_s,duration_s,mean_band_power,peak_frame,peak_band_dbfs,peak_bin,peak_hz"
          ).split(",")
SIZE, RATE = 32, 8000
WINDOW = [math.sin(math.pi * j / SIZE) ** 2 for j in range(SIZE)]
GAIN = math.fsum(w * w for w in WINDOW)


def block(k, level):
    return [round(32768 * level * math.cos(math.tau * k * j / SIZE)) for j in range(SIZE)]


def measure(samples, low, high):
    # Missing samples in a short window contribute zero. The denominator
    # remains the energy of the entire periodic window.
    values = [w * x for w, x in zip(WINDOW, samples)]
    powers, heights = [], []
    for k in range(low, high + 1):
        angle = math.tau * k / SIZE
        re = math.fsum(x * math.cos(angle * j) for j, x in enumerate(values))
        im = math.fsum(x * math.sin(angle * j) for j, x in enumerate(values))
        copies = 1 if k in (0, SIZE // 2) else 2
        powers.append(copies * (re * re + im * im) / (SIZE * GAIN))
        heights.append(copies * math.hypot(re, im))
    power = math.fsum(powers)
    if low == 0 and high == SIZE // 2:
        power = math.fsum(x * x for x in values) / GAIN
    # Roundoff in direct sine/cosine summation can obscure exact ties.
    maximum = max(heights)
    peak = next(i for i, height in enumerate(heights)
                if math.isclose(height, maximum, rel_tol=1e-13))
    return power, low + peak


def groups(measurements, db, gap, minimum):
    active = [i for i, (power, _) in enumerate(measurements)
              if power > 0 and 10 * math.log10(power) >= db]
    runs = []
    for frame in active:
        if not runs or frame - runs[-1][-1] > gap + 1:
            runs.append([])
        runs[-1].append(frame)
    return [run for run in runs if len(run) >= minimum]


class EventTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="sweepglass events ")
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.source = self.root / "signal.wav"

    def invoke(self, *options):
        cmd = [BINARY, self.source, "--quiet", "--fft", SIZE, *options]
        result = subprocess.run(list(map(str, cmd)), cwd=self.root, text=True,
                                capture_output=True, timeout=20)
        self.assertEqual(result.returncode, 0, f"{result.args!r}\n{result.stderr}")

    def compare(self, samples, *, bits=16, right=None, channel="mix", rate=RATE,
                hop=SIZE, first=0, last=SIZE // 2, start=0, end=None,
                db=-50, gap=0, minimum=1):
        if end is None:
            end = len(samples)
        if right is None:
            raw = samples
        else:
            self.assertEqual(len(samples), len(right))
            raw = [value for pair in zip(samples, right) for value in pair]
            if channel == "side":
                samples = [(a - b) / 2 for a, b in zip(samples, right)]
            elif channel in ("mid", "mix"):
                samples = [(a + b) / 2 for a, b in zip(samples, right)]
            elif channel == 2:
                samples = right
        self.source.write_bytes(wav(fmt(bits, 1 if right is None else 2, rate), pcm(raw, bits)))
        args = ["--hop", hop, "--channel", channel, "--start-sample", start, "--end-sample", end]
        if first or last < SIZE // 2:
            args += ["--min-hz", first * rate / SIZE, "--max-hz", last * rate / SIZE]
        controls = []
        if db != -50:
            controls += ["--event-db", db]
        if gap:
            controls += ["--event-gap", gap]
        if minimum != 1:
            controls += ["--event-min", minimum]
        with tempfile.TemporaryDirectory(dir=self.root) as folder:
            out = Path(folder)
            events, features = out / "events.csv", out / "features.csv"
            self.invoke(*args, "--events", events, *controls)
            original = events.read_bytes()
            self.invoke(*args, "--features", features)
            previous = features.read_bytes()
            # A high display floor suppresses most peaks but must not
            # affect frame power, event activity or the selected raw bin.
            self.invoke(*args, "--force", "--features", features, "--events", events,
                        "--peaks", out / "peaks.csv", "--floor-db", -1, "--top", 1, *controls)
            self.assertEqual(events.read_bytes(), original)
            self.assertEqual(features.read_bytes(), previous)
            header, rows = read_csv(events)
            feature_rows = read_csv(features)[1]
        self.assertEqual(header, HEADER)

        normalized = [x / (1 << (bits - 1)) for x in samples]
        starts = list(range(start, max(start + 1, end - SIZE + 1), hop))
        measured = [measure(normalized[j:min(j + SIZE, end)], first, last) for j in starts]
        self.assertEqual(len(feature_rows), len(starts))
        for (power, _), feature in zip(measured, feature_rows):
            self.assertTrue(math.isclose(float(feature["band_power"]), power,
                                         rel_tol=1e-10, abs_tol=1e-28))
        expected = groups(measured, db, gap, minimum)
        self.assertEqual(len(rows), len(expected))

        def boundary(index):
            if index == 0:
                return start
            if index == len(starts):
                return min(starts[-1] + SIZE, end)
            # Round the midpoint of neighboring window centers upward.
            return (starts[index - 1] + starts[index] + SIZE + 1) // 2

        for event_id, (row, frames) in enumerate(zip(rows, expected), 1):
            begin, stop = boundary(frames[0]), boundary(frames[-1] + 1)
            self.assertEqual([int(row[key]) for key in HEADER[:6]],
                             [event_id, frames[0], frames[-1], len(frames), begin, stop])
            for key, count in zip(HEADER[6:9], (begin, stop, stop - begin)):
                self.assertAlmostEqual(float(row[key]), count / rate, delta=1e-12)
            power = math.fsum(measured[i][0] for i in frames) / len(frames)
            self.assertTrue(math.isclose(float(row["mean_band_power"]), power, rel_tol=1e-10))
            winner = max(frames, key=lambda i: measured[i][0])
            level, k = measured[winner]
            self.assertEqual(int(row["peak_frame"]), winner)
            self.assertAlmostEqual(float(row["peak_band_dbfs"]), 10 * math.log10(level), delta=1e-9)
            self.assertEqual(int(row["peak_bin"]), k)
            self.assertAlmostEqual(float(row["peak_hz"]), k * rate / SIZE, delta=1e-10)
        return rows

    def test_defaults_and_silent_input(self):
        self.assertEqual(self.compare([0] * 96, db=-240), [])
        # With a quarter-rate sine, 146 counts fall below -50 dBFS
        # in mean-square power, while 147 counts clear that threshold.
        levels = [145, 146, 147, 148, 0, 147]
        samples = [s for a in levels for s in [a, 0, -a, 0] * (SIZE // 4)]
        rows = self.compare(samples)
        self.assertEqual([(r["first_frame"], r["last_frame"]) for r in rows],
                         [("2", "3"), ("5", "5")])

    def test_bridged_frames_do_not_count_toward_mean_or_minimum(self):
        levels = [.5, 0, 0, .5, .25, .0625, .75, 0, 0, .375, 0, .625, 0, 0, .5, 0]
        samples = [s for a in levels for s in block(8, a)]
        for gap, minimum, counts in [(0, 1, [1, 2, 1, 1, 1, 1]), (1, 2, [3, 2]),
                                     (1, 3, [3]), (1, 4, []), (2, 1, [7])]:
            with self.subTest(gap=gap, minimum=minimum):
                rows = self.compare(samples, db=-20, gap=gap, minimum=minimum)
                self.assertEqual([int(row["active_frames"]) for row in rows], counts)

    def test_shifted_overlaps_and_ignored_tail(self):
        for hop in (9, 10):
            with self.subTest(hop=hop):
                rng = random.Random(659)
                start = 11
                stop = start + SIZE + 10 * hop  # last complete window ends here
                samples = [-32768] * start + [0] * (stop - start) + [32767] * 40
                for offset in (start, start + 4 * hop + 9, stop - 11):
                    samples[offset:offset + 11] = [rng.randrange(-30000, 30000) for _ in range(11)]
                rows = self.compare(samples, rate=44100, hop=hop, start=start, end=stop + 5, db=-31)
                self.assertGreaterEqual(len(rows), 2)
                self.assertEqual(int(rows[0]["start_sample"]), start)
                self.assertEqual(int(rows[-1]["end_sample_exclusive"]), stop)

    def test_one_short_real_interval_and_one_sample_hann_zero(self):
        samples = [32767] * 9 + block(7, .65)[:13] + [-32768] * 41
        rows = self.compare(samples, start=9, end=22, hop=3)
        self.assertEqual([(r["start_sample"], r["end_sample_exclusive"]) for r in rows],
                         [("9", "22")])
        self.assertEqual(self.compare(samples, start=9, end=10, db=-240), [])
        self.assertEqual(len(self.compare(samples[9:22], hop=5)), 1)

    def test_raw_bin_ties_and_earliest_peak_frame(self):
        impulse = [0] * SIZE
        impulse[SIZE // 2] = 16384
        # Every interior bin has identical raw amplitude. The first one wins.
        for first, last, expected in [(0, 16, 1), (3, 10, 3), (16, 16, 16)]:
            with self.subTest(first=first):
                row, = self.compare(impulse * 3, first=first, last=last)
                self.assertEqual((int(row["peak_frame"]), int(row["peak_bin"])), (0, expected))

    def test_total_power_selects_frame_and_amplitude_selects_bin(self):
        # Two simultaneous tones beat the larger individual peak in frame 0.
        pair = [a + b for a, b in zip(block(5, .50), block(12, .45))]
        row, = self.compare(block(8, .625) + pair + pair)
        self.assertEqual((row["peak_frame"], row["peak_bin"]), ("1", "5"))
        # DC contributes more power per bin than the quarter-rate tone,
        # but its raw amplitude (.25) is lower than the tone's (.3125).
        row, = self.compare([x + 8192 for x in block(8, .3125)])
        self.assertEqual(row["peak_bin"], "8")

    def test_stereo_channels_and_cropped_band_shoulders(self):
        mid = [s for a in (.5, .5, 0, .125, .5) for s in block(3, a)]
        side = [s for a in (0, .125, .375, .5, 0) for s in block(11, a)]
        left = [m + s for m, s in zip(mid, side)]
        right = [m - s for m, s in zip(mid, side)]
        for channel in ("mix", "mid", "side", 1, 2):
            with self.subTest(channel=channel):
                rows = self.compare(left, right=right, channel=channel, first=10, last=12, db=-18)
                self.assertEqual(len(rows), 0 if channel in ("mix", "mid") else 1)
        # Bin 12 is a shoulder of bin 11, not a separate local maximum.
        row, = self.compare(left, right=right, channel="side", first=12, last=12, db=-22)
        self.assertEqual(row["peak_bin"], "12")

    def test_hann_constant_at_every_size_without_threshold_slack(self):
        with tempfile.TemporaryDirectory(dir=self.root) as temp:
            folder = Path(temp)
            table, features, bins = [folder / f for f in ("events.csv", "levels.csv", "bins.csv")]
            limit = 1 << 31
            for log_size in range(4, 17):
                size = 1 << log_size
                with self.subTest(size=size):
                    # Sample 0 is irrelevant to a Hann transform, even when it
                    # differs sharply from the rest of the frame.
                    samples = [0] + [-limit] * (size - 1) + [1 - limit] * size
                    self.source.write_bytes(wav(fmt(32), pcm(samples, 32)))
                    proc = subprocess.run([str(BINARY), str(self.source), "--fft", str(size),
                                           "--hop", str(size), "--events", str(table),
                                           "--features", str(features), "--spectrum", str(bins),
                                           "--event-db", "0", "--force", "--quiet"],
                                          timeout=20, capture_output=True)
                    self.assertEqual(proc.returncode, 0, proc.stderr)
                    event, = read_csv(table)[1]
                    self.assertEqual((event["first_frame"], event["last_frame"]), ("0", "0"))
                    self.assertEqual(float(event["peak_band_dbfs"]), 0.0)
                    powers = [float(r["band_power"]) for r in read_csv(features)[1]]
                    self.assertEqual(powers, [1.0, ((limit - 1) / limit) ** 2])
                    with bins.open(newline="") as inp:
                        for row in csv.DictReader(inp):
                            amplitude = 1.0 - int(row["frame"]) / limit if int(row["bin"]) <= 1 else 0.0
                            self.assertEqual(float(row["amplitude"]), amplitude)

    def test_full_scale_and_one_count_threshold_round_trip(self):
        full, = self.compare([-32768] * SIZE, db=0)
        self.assertEqual(float(full["peak_band_dbfs"]), 0)
        tiny = [1, 0, -1, 0] * (SIZE // 4)
        row, = self.compare(tiny, bits=32, db=-240)
        self.assertEqual(self.compare(tiny, bits=32, db=-180), [])
        # The analyzer's own printed dB value is an inclusive threshold.
        # Do not invert a decimal logarithm in the test for this equality.
        db = float(row["peak_band_dbfs"])
        for value, active in [(db, True), (math.nextafter(db, -math.inf), True),
                              (math.nextafter(db, math.inf), False)]:
            with self.subTest(threshold=value):
                path = self.root / "boundary.csv"
                self.invoke("--events", path, "--event-db", repr(value), "--force")
                self.assertEqual(bool(read_csv(path)[1]), active)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
