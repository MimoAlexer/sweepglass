"""Independent sample-by-sample checks for whole-selection channel statistics."""

from itertools import groupby
import math
from pathlib import Path
import random
import struct
import subprocess
import sys
import tempfile
import unittest

if __package__:
    from .test_cli import PCM_GUID, fmt, pcm, read_csv, wav
else:
    from test_cli import PCM_GUID, fmt, pcm, read_csv, wav


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
HEADER = ("channel,speaker,start_sample,end_sample_exclusive,samples,minimum,maximum,"
          "dc_offset,rms,rms_dbfs,ac_rms,peak,peak_dbfs,peak_sample,crest_db,zero_samples,"
          "negative_rail_samples,positive_rail_samples,longest_rail_run").split(",")


def dbfs(x):
    return 20 * math.log10(x) if x else -math.inf


def reference(values, valid, start):
    """Accumulate in arbitrary-precision PCM counts, including the variance numerator."""
    scale = 1 << (valid - 1)
    negative, positive = -scale, scale - 1
    n = len(values)
    total = sum(values)
    squares = sum(v * v for v in values)
    rms = math.sqrt(squares / n) / scale
    ac = math.sqrt(n * squares - total * total) / (n * scale)
    first_peak = max(range(n), key=lambda i: abs(values[i]))
    peak = abs(values[first_peak]) / scale
    longest = max((sum(1 for _ in run) for value, run in groupby(values)
                   if value in (negative, positive)), default=0)
    return {
        "start_sample": start, "end_sample_exclusive": start + n, "samples": n,
        "minimum": min(values) / scale, "maximum": max(values) / scale,
        "dc_offset": total / (n * scale), "rms": rms, "rms_dbfs": dbfs(rms),
        "ac_rms": ac, "peak": peak, "peak_dbfs": dbfs(peak),
        "peak_sample": start + first_peak, "crest_db": dbfs(peak / rms) if rms else None,
        "zero_samples": values.count(0), "negative_rail_samples": values.count(negative),
        "positive_rail_samples": values.count(positive), "longest_rail_run": longest,
    }


class ChannelStatsTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="sweepglass channel stats ")
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.source = self.root / "signal.wav"

    def write(self, channels, bits=16, valid=None, mask=None):
        self.channels = channels
        self.valid = valid if valid is not None else bits
        self.assertEqual(len(set(map(len, channels))), 1)
        if mask is None:
            self.assertEqual(self.valid, bits)
            spec = fmt(bits, len(channels))
        else:
            extension = struct.pack("<HHI", 22, self.valid, mask) + PCM_GUID
            spec = fmt(bits, len(channels), tag=0xfffe, extra=extension)
        interleaved = (v << (bits - self.valid) for group in zip(*channels) for v in group)
        self.source.write_bytes(wav(spec, pcm(interleaved, bits)))

    def check(self, *args, start=0, end=None, speakers=None):
        end = len(self.channels[0]) if end is None else end
        labels = speakers if speakers is not None else [""] * len(self.channels)
        with tempfile.TemporaryDirectory(dir=self.root) as folder:
            target = Path(folder) / "channel stats.csv"
            command = [BINARY, self.source, "--channel-stats", target, "--quiet", *args]
            proc = subprocess.run(list(map(str, command)), cwd=self.root, capture_output=True,
                                  text=True, timeout=30)
            self.assertEqual(proc.returncode, 0, f"{proc.args!r}\n{proc.stderr}")
            header, rows = read_csv(target)
            data = target.read_bytes()
        self.assertEqual(header, HEADER)
        self.assertEqual(len(rows), len(self.channels))
        self.assertEqual([row["speaker"] for row in rows], labels)
        for j, (row, channel) in enumerate(zip(rows, self.channels), 1):
            self.assertEqual(int(row["channel"]), j)
            for name, value in reference(channel[start:end], self.valid, start).items():
                with self.subTest(channel=j, field=name):
                    if value is None:
                        self.assertEqual(row[name], "")
                    elif isinstance(value, int):
                        self.assertEqual(int(row[name]), value)
                    elif math.isinf(value):
                        self.assertEqual(float(row[name]), value)
                    elif name in ("rms_dbfs", "peak_dbfs", "crest_db"):
                        self.assertAlmostEqual(float(row[name]), value, delta=1e-10)
                    else:
                        # Keep sub-LSB RMS and tiny nonzero means observable.
                        tolerance = 2e-7 if name == "ac_rms" else 1e-11
                        self.assertTrue(math.isclose(float(row[name]), value,
                                                     rel_tol=tolerance, abs_tol=1e-20),
                                        f"{row[name]} != {value}")
        return rows, data

    def test_all_container_depths_and_unselected_channels(self):
        rng = random.Random(174)
        for bits in (8, 16, 24, 32):
            with self.subTest(bits=bits):
                scale = 1 << (bits - 1)
                channels = [[rng.randrange(-scale, scale) for _ in range(245)] for _ in range(3)]
                channels[0][7:11] = [0, -scale, 0, scale - 1]
                channels[1][-5:] = [scale - 1] * 5
                channels[2][101:109] = [-scale] * 8
                self.write(channels, bits)
                _, baseline = self.check()
                _, numbered = self.check("--channel", 2, "--fft", 32, "--hop", 9)
                self.assertEqual(numbered, baseline)

    def test_run_polarity_time_crop_and_earliest_peak_tie(self):
        negative, positive = -32768, 32767
        # The time range cuts through two ongoing runs. Switching
        # directly between rails must reset the length on each switch.
        inside = ([negative] * 3 + [positive] * 4 + [negative] * 5 + [0, 0]
                  + [positive] * 2 + [negative] * 2 + [positive] * 3)
        left = [negative] * 9 + inside + [positive] * 11
        right = [0] * len(left)
        right[12], right[17] = -23000, 23000
        self.write([left, right])
        rows, _ = self.check("--start-s", ".001125", "--end-s", ".00375",
                             "--fft", 16, "--hop", 7, start=9, end=30)
        self.assertEqual([r["peak_sample"] for r in rows], ["9", "12"])
        self.assertEqual([r["longest_rail_run"] for r in rows], ["5", "0"])

    def test_silence_one_sample_and_constant_offset(self):
        self.write([[0] * 73, [16384] * 73, [-32768] * 73])
        for stop in (14, 66):
            with self.subTest(stop=stop):
                rows, _ = self.check("--start-sample", 13, "--end-sample", stop,
                                     "--fft", 256, start=13, end=stop)
                self.assertEqual(rows[0]["crest_db"], "")
                self.assertEqual([int(row["peak_sample"]) for row in rows], [13] * 3)
                self.assertEqual([float(row["ac_rms"]) for row in rows], [0.0] * 3)

    def test_valid_precision_sets_both_rails(self):
        for bits, valid in [(8, 1), (8, 5), (16, 11), (24, 20), (32, 24)]:
            with self.subTest(bits=bits, valid=valid):
                low, high = -(1 << (valid - 1)), (1 << (valid - 1)) - 1
                samples = [low] * 7 + [high] * 5 + [low] * 2 + [0] * 4
                if valid > 1:
                    samples += [low + 1, high - 1, -1, 1]
                self.write([samples], bits, valid, mask=0)
                rows, _ = self.check()
                row = rows[0]
                self.assertEqual(int(row["negative_rail_samples"]), 9)
                # With one valid bit, the positive rail is itself zero.
                self.assertEqual(int(row["positive_rail_samples"]), 9 if valid == 1 else 5)

    def test_one_count_variation_at_large_dc_offset(self):
        n = 8193
        level = (1 << 31) - 11
        channels = [[level] * n, [level + int(i % 5 == 0) for i in range(n)],
                    [-level] * (n - 1) + [-level + 1], [-level, level] * (n // 2) + [1]]
        self.write(channels, bits=32)
        rows, _ = self.check("--fft", 1024, "--hop", 257)
        self.assertGreater(float(rows[2]["ac_rms"]), 0)
        self.assertLess(float(rows[2]["ac_rms"]), 1e-11)
        self.assertGreater(float(rows[3]["dc_offset"]), 0)

    def test_ignored_fft_tail_still_counts_once(self):
        start = 5
        covered = 64 + 3 * 17
        # All nonzero in-range samples of channel 1 lie after the last
        # complete window. The recording outside the selection is loud.
        tail = [0, -500, 500] + [32767] * 6 + [-32768] * 7
        end = start + covered + len(tail)
        left = [32767] * start + [0] * covered + tail + [-32768] * 8
        right = [1000 * (i % 7) for i in range(len(left))]
        self.write([left, right])
        crop = ("--start-sample", start, "--end-sample", end)
        features = self.root / "features.csv"
        rows, base = self.check(*crop, "--channel", 1, "--fft", 64, "--hop", 17,
                                "--features", features, "--stereo", "stereo.csv",
                                start=start, end=end)
        windows = read_csv(features)[1]
        self.assertEqual(len(windows), 4)
        self.assertTrue(all(float(r["rms"]) == 0 for r in windows))
        self.assertEqual(int(rows[0]["peak_sample"]), end - 7)
        self.assertEqual(int(rows[0]["longest_rail_run"]), 7)
        _, overlap = self.check(*crop, "--channel", "side", "--fft", 16, "--hop", 1,
                                "--min-hz", 500, "--max-hz", 3000, "--log-frequency",
                                "--png", "small.png", "--max-width", 3, "--max-height", 2,
                                "--psd", "power.csv", "--events", "events.csv", start=start, end=end)
        _, padded = self.check(*crop, "--channel", "mix", "--fft", 256,
                               "--pitch", "pitch.csv", start=start, end=end)
        self.assertEqual(overlap, base)
        self.assertEqual(padded, base)

    def test_sparse_mask_speaker_names_and_unknown_bit(self):
        mask = (1 << 0) | (1 << 3) | (1 << 9) | (1 << 17) | (1 << 31)
        self.write([[i * 1024, -i * 1200, i] * 19 for i in range(1, 6)],
                   bits=24, valid=20, mask=mask)
        self.check("--channel", "lFe", speakers=["FL", "LFE", "SL", "TBR", ""])

    def test_long_24_bit_stream_with_runs_crossing_read_boundaries(self):
        # Each three-channel sample frame is nine bytes, so a 64 KiB
        # decoder batch ends after 7,281 frames. Preserve runs across it,
        # multiple hops and the 65,536th sample of the selected region.
        start, end = 9111, 9111 + 65536 + 7301
        scale = 1 << 19
        rng = random.Random(8245)
        channels = [[rng.randrange(-scale + 1, scale - 1) for _ in range(end + 14)]
                    for _ in range(3)]
        channels[0][start + 7260:start + 7313] = [-scale] * 53
        channels[1][start + 16373:start + 16422] = [scale - 1] * 49
        channels[2][start + 65529:start + 65555] = [-scale] * 26
        channels[2][start + 65555:start + 65583] = [scale - 1] * 28
        self.write(channels, bits=24, valid=20, mask=0b1101)
        crop = ("--start-sample", start, "--end-sample", end)
        expected = dict(start=start, end=end, speakers=["FL", "FC", "LFE"])
        rows, base = self.check(*crop, **expected)
        self.assertEqual([int(r["longest_rail_run"]) for r in rows], [53, 49, 28])
        _, combined = self.check(*crop, "--channel", "fc", "--fft", 16384, "--hop", 7299,
                                 "--features", "large.csv", **expected)
        self.assertEqual(combined, base)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
