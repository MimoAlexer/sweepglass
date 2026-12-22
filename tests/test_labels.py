"""Exact event label formatting and independently placed PCM fixtures."""

import errno
import math
import os
from pathlib import Path
import re
import struct
import subprocess
import sys
import tempfile
import unittest

if __package__:
    from .test_cli import fmt, pcm, read_csv, wav
    from .test_rf64 import rf64
else:
    from test_cli import fmt, pcm, read_csv, wav
    from test_rf64 import rf64


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
MAX_RATE = (1 << 32) - 1
SIZE = 16
LINE = re.compile(rb"([0-9]+\.[0-9]{12})\t([0-9]+\.[0-9]{12})\tEvent ([1-9][0-9]*) "
                  rb"\(([0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?) Hz\)\n")


def timestamp(sample, rate):
    # Round half up in integer picoseconds before inserting the decimal.
    scale = 10**12
    ticks, remainder = divmod(sample * scale, rate)
    seconds, part = divmod(ticks + int(2 * remainder >= rate), scale)
    return f"{seconds}.{part:012d}".encode("ascii")


def tone(k, level):
    return [round(level * math.cos(math.tau * k * i / SIZE)) for i in range(SIZE)]


class LabelTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="sweepglass labels ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / "original audio.wav"

    def write(self, samples, rate, *, bits=16, channels=1):
        self.source.write_bytes(wav(fmt(bits, channels, rate), pcm(samples, bits)))

    def invoke(self, *args):
        cmd = [BINARY, self.source, "--quiet", "--fft", SIZE, *args]
        proc = subprocess.run(list(map(str, cmd)), cwd=self.root, capture_output=True, timeout=20)
        self.assertEqual(proc.returncode, 0, f"{proc.args!r}\n{proc.stderr!r}")

    def check(self, rate, expected, *args, hop=SIZE):
        """Each expected event gives absolute first sample, exclusive end and peak bin."""
        settings = ("--hop", hop, *args)
        with tempfile.TemporaryDirectory(dir=self.root) as tmp:
            folder = Path(tmp)
            events, labels = folder / "events.csv", folder / "Audacity labels.txt"
            self.invoke("--events", events, *settings)
            original = events.read_bytes()
            rows = read_csv(events)[1]
            self.assertEqual(len(rows), len(expected))
            for number, (row, (start, end, k)) in enumerate(zip(rows, expected), 1):
                self.assertEqual(tuple(int(row[key]) for key in
                                       ("event_id", "start_sample", "end_sample_exclusive", "peak_bin")),
                                 (number, start, end, k))
                self.assertEqual(float(row["peak_hz"]), k * rate / SIZE)
            self.check_labels(folder, labels, events, original, settings, expected, rate)

    def check_labels(self, folder, labels, events, original, settings, expected, rate):
        self.invoke("--labels", labels, *settings)
        payload = labels.read_bytes()
        combined = folder / "both.txt"
        self.invoke(*settings, "--labels", combined, "--events", events, "--force")
        self.assertEqual(events.read_bytes(), original)
        self.assertEqual(combined.read_bytes(), payload)
        if not expected:
            self.assertEqual(payload, b"")
        lines = payload.splitlines(keepends=True)
        self.assertEqual(len(lines), len(expected))
        for number, (line, (start, end, k)) in enumerate(zip(lines, expected), 1):
            match = LINE.fullmatch(line)
            self.assertIsNotNone(match, line)
            first, last, event_id, frequency = match.groups()
            self.assertEqual((first, last), (timestamp(start, rate), timestamp(end, rate)))
            self.assertEqual(int(event_id), number)
            self.assertEqual(float(frequency), k * rate / SIZE)

    def test_quiet_and_filtered_results_are_empty_files(self):
        self.write([0] * 129, 8000)
        self.check(8000, [], "--event-db", -240, hop=1)
        self.write(tone(4, 25000) + [0] * SIZE, 8000)
        self.check(8000, [], "--event-min", 2)

    def test_exact_half_picoseconds_round_up_for_both_endpoints(self):
        # At this rate one sample is exactly 122070312.5 picoseconds.
        # Both ties would round down under ties-to-even.
        rate = 8192
        self.assertEqual(timestamp(1, rate), b"0.000122070313")
        self.assertEqual(timestamp(17, rate), b"0.002075195313")
        self.write([0] + tone(4, 24000), rate)
        self.check(rate, [(1, 17, 4)], "--start-sample", 1)

    def test_odd_hop_midpoints_crop_and_incomplete_tail_at_44100(self):
        # Hop 9 places the first internal midpoint at 12.5 samples.
        # The crop rounds to [42, 136). Only samples [42, 130) are analyzed.
        # Each impulse lies at just one window center, outside all others.
        samples = [-32768] * 42 + [0] * 88 + [32767] * 30
        for frame in (0, 2, 5, 8):
            samples[42 + 8 + 9 * frame] = -32768
        self.write(samples, 44100)
        self.check(44100, [(42, 55, 1), (64, 73, 1), (91, 100, 1), (118, 130, 1)],
                   "--start-s", ".00095", "--end-s", ".00308", hop=9)

    def test_uint32_rate_one_and_three_sample_intervals(self):
        # With a full-scale impulse and N=16, peak power is 1/6 (-7.78 dB).
        # One position away it is -8.12 dB, two away it is -9.16 dB.
        # All interior bins tie at the center. The first bin is selected.
        samples = [0] * 64
        samples[20] = samples[41] = -128
        self.write(samples, MAX_RATE, bits=8)
        for db, radius in [(-8, 0), (-8.2, 1)]:
            with self.subTest(db=db):
                events = [(i - radius, i + radius + 1, 1) for i in (20, 41)]
                self.check(MAX_RATE, events, "--event-db", db, "--start-sample", 7, hop=1)

    def test_bridging_minimum_count_and_peak_frequency(self):
        # The first isolated event is filtered out. The low level in
        # frame 8 is below threshold and cannot bridge frames 6 and 9.
        blocks = [(4, 19000), (0, 0), (0, 0), (3, 17000), (0, 0), (5, 24576),
                  (4, 14000), (0, 0), (4, 1200), (2, 25000), (7, 15000)]
        self.write([s for k, level in blocks for s in tone(k, level)], 44100)
        self.check(44100, [(48, 112, 5), (144, 176, 2)], "--event-db", -16,
                   "--event-gap", 1, "--event-min", 2)

    def test_stereo_side_and_selected_band(self):
        # Mid has bin 5 continuously. Side has an unrelated continuous bin 2
        # and just two windows with bin 5, both well below the display floor.
        samples = []
        for i in range(5):
            for mid, low, high in zip(tone(5, 10000), tone(2, 12000), tone(5, 8000 * (i % 2))):
                side = low + high
                samples.extend((mid + side, mid - side))
        self.write(samples, 8000, channels=2)
        self.check(8000, [(16, 32, 5), (48, 64, 5)], "--channel", "side",
                   "--min-hz", 2500, "--max-hz", 2500, "--floor-db", -1)

    def test_dc_nyquist_and_short_padded_selection(self):
        samples = [-32768] * SIZE + [0] * SIZE + tone(8, 16384)
        self.write(samples, 8000)
        # On the full band a Nyquist cosine ties its lower Hann shoulder.
        self.check(8000, [(0, 16, 0)], "--max-hz", 0)
        self.check(8000, [(32, 48, 8)], "--min-hz", 4000)
        # Restrict to a single bin to make the frequency of the truncated
        # waveform unambiguous. The label must exclude the five pad samples.
        self.check(8000, [(32, 43, 8)], "--start-sample", 32, "--end-sample", 43,
                   "--min-hz", 4000, "--max-hz", 4000, hop=3)

    def test_late_rf64_sample_positions_keep_all_twelve_decimals(self):
        # Beyond four GiB, double seconds at 44.1 kHz can no longer represent
        # picosecond boundaries. Only the header and the final 48 bytes exist.
        rate, start = 44100, (1 << 32) + 38
        tail = bytes([224, 128, 32, 128]) * 4 + bytes([128]) * 16 + bytes(128 + x for x in tone(6, 64))
        total = start + len(tail)
        body = fmt(8, 1, rate) + struct.pack("<4sI", b"data", 0xffffffff)
        head = rf64(body, total, total, trailing_bytes=total)
        with self.source.open("w+b", buffering=0) as stream:
            stream.seek(1 << 20)
            stream.write(b"\0")
            blocks = getattr(os.fstat(stream.fileno()), "st_blocks", None)
            if blocks is None or blocks * 512 >= (1 << 18):
                self.skipTest("sparse files unavailable")
            stream.seek(0)
            stream.truncate(0)
            stream.write(head)
            try:
                stream.seek(len(head) + start)
                stream.write(tail)
            except OSError as error:
                if error.errno in (errno.EFBIG, errno.EOVERFLOW, errno.ENOSPC, errno.EINVAL):
                    self.skipTest("filesystem cannot hold this sparse RF64 recording")
                raise
            self.assertLess(os.fstat(stream.fileno()).st_blocks * 512, 1 << 20)
        self.check(rate, [(start, start + 16, 4), (start + 32, total, 6)],
                   "--start-sample", start, "--end-sample", total)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
