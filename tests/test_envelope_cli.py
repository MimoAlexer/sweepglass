"""Numerical envelope checks from integer PCM and exact column boundaries."""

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
HEADER = ("column,start_sample,end_sample_exclusive,samples,minimum,minimum_sample,"
          "maximum,maximum_sample,dc_offset,rms").split(",")


def reference(values, scale, start, stop, columns):
    """Invert sample assignment with integer ceilings, keeping exact sums and squares."""
    length = stop - start
    width = min(length, columns)
    edges = [start + (j * length + width - 1) // width for j in range(width + 1)]
    for j, (first, end) in enumerate(zip(edges, edges[1:])):
        samples = values[first:end]
        low, high = min(samples), max(samples)
        yield (j, first, end, len(samples), low / scale, first + samples.index(low),
               high / scale, first + samples.index(high), sum(samples) / (len(samples) * scale),
               math.sqrt(sum(x * x for x in samples) / len(samples)) / scale)


class EnvelopeTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="sweepglass envelope ")
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.source = self.root / "input signal.wav"

    def write(self, channels, bits=16, valid=None, mask=None):
        self.assertEqual(len(set(map(len, channels))), 1)
        valid = bits if valid is None else valid
        self.scale = 1 << (valid - 1)
        if mask is None:
            self.assertEqual(bits, valid)
            spec = fmt(bits, len(channels))
        else:
            spec = fmt(bits, len(channels), tag=0xfffe,
                       extra=struct.pack("<HHI", 22, valid, mask) + PCM_GUID)
        raw = (x << (bits - valid) for frame in zip(*channels) for x in frame)
        self.source.write_bytes(wav(spec, pcm(raw, bits)))

    def invoke(self, *args):
        cmd = [BINARY, self.source, "--quiet", *args]
        proc = subprocess.run(list(map(str, cmd)), cwd=self.root, capture_output=True,
                              text=True, timeout=30)
        self.assertEqual(proc.returncode, 0, f"{proc.args!r}\n{proc.stderr}")

    def check(self, values, *args, columns=None, divisor=1, channel="mix",
              start=0, stop=None, seconds=None):
        stop = len(values) if stop is None else stop
        options = ["--channel", channel, *args]
        if columns is not None:
            options += ["--columns", columns]
        if seconds:
            options += ["--start-s", seconds[0], "--end-s", seconds[1]]
        elif start or stop != len(values):
            options += ["--start-sample", start, "--end-sample", stop]
        with tempfile.TemporaryDirectory(dir=self.root) as folder:
            path = Path(folder) / "envelope.csv"
            self.invoke("--envelope", path, *options)
            fields, rows = read_csv(path)
            data = path.read_bytes()
        self.assertEqual(fields, HEADER)
        requested = 1152 if columns is None else columns
        self.assertEqual(len(rows), min(requested, stop - start))
        self.assertEqual(sum(int(row["samples"]) for row in rows), stop - start)
        expected = reference(values, self.scale * divisor, start, stop, requested)
        for row, target in zip(rows, expected):
            for key, value in zip(HEADER, target):
                if isinstance(value, int):
                    self.assertEqual(int(row[key]), value, (row["column"], key))
                else:
                    # Integer mid/side and numbered samples have exact
                    # binary scale factors. A three-way mean may round.
                    tolerance = 2e-16 if divisor == 3 else 1e-20
                    self.assertTrue(math.isclose(float(row[key]), value,
                                                 rel_tol=1e-12, abs_tol=tolerance),
                                    f"column {row['column']} {key}: {row[key]} != {value}")
        return rows, data

    def test_uneven_width_absolute_extrema_and_ties(self):
        selected = [-6000, 9000, -6000, 9000, -8, -16, -8, 42, 42, 42, 42,
                    0, 0, 0, 32767, -32768, 32767]
        samples = [32767] * 4 + selected + [-32768] * 5
        self.write([samples])
        rows, _ = self.check(samples, columns=5, start=4, stop=21, seconds=(".0005", ".002625"))
        self.assertEqual([int(row["samples"]) for row in rows], [4, 3, 4, 3, 3])
        self.assertEqual([(int(r["minimum_sample"]), int(r["maximum_sample"])) for r in rows],
                         [(4, 5), (9, 8), (11, 11), (15, 15), (19, 18)])

    def test_short_intervals_do_not_export_padding(self):
        samples = [-32768, 0, 23, 0, 0, 0, 0, -7, -7, 32767, 1, 8, -32768]
        self.write([samples])
        for first, end in [(2, 3), (3, 7), (1, 12)]:
            with self.subTest(first=first, end=end):
                rows, _ = self.check(samples, "--fft", 2048, "--features", "short.csv",
                                     "--force", columns=50, start=first, stop=end)
                self.assertTrue(all(row["samples"] == "1" for row in rows))
                frame, = read_csv(self.root / "short.csv")[1]
                self.assertEqual(int(frame["valid_samples"]), end - first)

    def test_default_one_and_maximum_columns(self):
        samples = [(73 * i + 19 * (i // 7)) % 256 - 128 for i in range(16391)]
        self.write([samples], bits=8)
        rows, default = self.check(samples)
        self.assertEqual(len(rows), 1152)
        self.assertEqual(self.check(samples, columns=1152)[1], default)
        self.check(samples, columns=16384)
        stats = self.root / "channel.csv"
        one, _ = self.check(samples, "--channel-stats", stats, columns=1)
        channel, = read_csv(stats)[1]
        for key in ("minimum", "maximum", "rms", "dc_offset"):
            self.assertAlmostEqual(float(one[0][key]), float(channel[key]), delta=1e-12)

    def test_signed_stereo_channel_views(self):
        rng = random.Random(309)
        left = [-32768, 32767, 1, -1] + [rng.randrange(-32768, 32768) for _ in range(115)]
        right = [32767, -32768, -2, 2] + [rng.randrange(-32768, 32768) for _ in range(115)]
        self.write([left, right])
        mid = [a + b for a, b in zip(left, right)]
        side = [a - b for a, b in zip(left, right)]
        mix = self.check(mid, channel="mix", divisor=2, columns=37)[1]
        self.assertEqual(self.check(mid, channel="mid", divisor=2, columns=37)[1], mix)
        self.check(side, channel="side", divisor=2, columns=37)
        self.check(left, channel=1, columns=37)
        self.check(right, channel=2, columns=37)

    def test_three_channel_mean_and_speaker_view(self):
        rng = random.Random(880)
        channels = [[rng.randrange(-524288, 524288) for _ in range(295)] for _ in range(3)]
        self.write(channels, bits=24, valid=20, mask=(1 << 0) | (1 << 3) | (1 << 9))
        self.check([sum(frame) for frame in zip(*channels)], columns=41, divisor=3)
        labels = self.check(channels[1], columns=41, channel="lfe")[1]
        self.assertEqual(self.check(channels[1], columns=41, channel=2)[1], labels)

    def test_tail_overlap_and_waveform_share_one_selection(self):
        # The first four complete FFT frames are silent. All real signal
        # lies in the last 16 selected samples that the FFT ignores.
        start = 5
        covered = 64 + 3 * 17
        tail = [-32768] * 4 + [32767] * 5 + [0] * 7
        samples = [32767] * start + [0] * covered + tail + [-32768] * 19
        stop = start + covered + len(tail)
        self.write([samples])
        bounds = dict(start=start, stop=stop, columns=11)
        _, original = self.check(samples, **bounds)
        features = self.root / "f.csv"
        chart = self.root / "waveform.svg"
        _, combined = self.check(samples, "--fft", 64, "--hop", 17, "--features", features,
                                 "--waveform", chart, "--channel-stats", "stats.csv",
                                 "--png", "small.png", "--max-width", 2, "--max-height", 3,
                                 **bounds)
        self.assertEqual(original, combined)
        frames = read_csv(features)[1]
        self.assertEqual(len(frames), 4)
        self.assertTrue(all(float(row["rms"]) == 0 for row in frames))
        self.assertTrue(chart.stat().st_size)
        _, overlapping = self.check(samples, "--fft", 16, "--hop", 1, "--psd", "overlap.csv",
                                    "--min-hz", 500, "--max-hz", 3500, **bounds)
        self.assertEqual(original, overlapping)
        _, padded = self.check(samples, "--fft", 256, "--pitch", "padded.csv", **bounds)
        self.assertEqual(original, padded)

    def test_dc_offset_and_sparse_single_count_samples(self):
        n, high = 8193, (1 << 31) - 10
        samples = ([high] * (n - 1) + [high + 1] + [-high] * (n - 1) + [-high + 1]
                   + [-high, high] * (n // 2) + [1] + [0] * (n - 1) + [-1])
        self.write([samples], bits=32)
        rows, _ = self.check(samples, columns=4)
        self.assertGreater(float(rows[2]["dc_offset"]), 0)
        self.assertGreater(float(rows[3]["rms"]), 0)
        self.assertEqual(int(rows[3]["minimum_sample"]), 4 * n - 1)

    def test_sparse_impulses_straddle_stream_and_column_boundaries(self):
        first, count, columns = 11507, 71239, 127
        left = [0] * (first + count + 17)
        right = [0] * len(left)
        cuts = [10922, 16384, 65536]
        cuts.extend((j * count + columns - 1) // columns for j in (1, 19, 57, 126))
        for cut in cuts:
            left[first + cut - 1] = -524288
            right[first + cut] = -524287
        right[first] = 331
        left[first + count - 1] = 523011
        self.write([left, right], bits=24, valid=20, mask=3)
        side = [a - b for a, b in zip(left, right)]
        options = dict(divisor=2, channel="side", start=first, stop=first + count, columns=columns)
        _, base = self.check(side, **options)
        _, combined = self.check(side, "--fft", 16384, "--hop", 10923, "--stereo", "pair.csv",
                                 "--features", "features.csv", "--channel-stats", "meters.csv",
                                 **options)
        self.assertEqual(combined, base)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
