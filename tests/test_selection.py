"""Black-box tests for time and frequency selection in all three exports."""

import errno
import math
import os
from pathlib import Path
import random
import struct
import subprocess
import sys
import tempfile
import unittest

if __package__:
    from .test_cli import fmt, pcm, read_csv, read_rgb, wav
else:
    from test_cli import fmt, pcm, read_csv, read_rgb, wav


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"


def tone(k, size=64):
    return [round(24576 * math.cos(math.tau * k * i / size)) for i in range(size)]


class SelectionTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="sweepglass selection ")
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.source = self.root / "signal.wav"

    def export(self, *args, size=64, hop=16, invalid=False):
        with tempfile.TemporaryDirectory(dir=self.root) as folder:
            out = Path(folder)
            bins, peaks, image = out / "bins.csv", out / "peaks.csv", out / "map.png"
            command = [BINARY, self.source, "--fft", size, "--hop", hop, "--floor-db", -60,
                       "--spectrum", bins, "--peaks", peaks, "--png", image, *args]
            result = subprocess.run(list(map(str, command)), cwd=out, timeout=10,
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 2 if invalid else 0,
                             f"{result.args!r}\n{result.stdout}\n{result.stderr}")
            if invalid:
                self.assertTrue(result.stderr.strip())
                self.assertEqual(list(out.iterdir()), [])
                return
            return read_csv(bins)[1], read_csv(peaks)[1], read_rgb(self, image)

    def test_aligned_time_range_matches_full_analysis(self):
        # Seek into packed stereo PCM. A seek in bytes or single-channel
        # samples, or a copied overlap from outside the slice, will disagree.
        rng = random.Random(411)
        pcm24 = [rng.randrange(-(1 << 22), 1 << 22) for _ in range(480 * 2)]
        self.source.write_bytes(wav(fmt(24, 2), pcm(pcm24, 24)))
        full = self.export("--channel", 2)
        clip = self.export("--channel", 2, "--start-s", "0.012", "--end-s", "0.043")
        # Selected samples [96, 344) give twelve complete windows, plus
        # eight trailing samples that cannot fill a thirteenth window.
        starts = list(range(96, 344 - 64 + 1, 16))
        self.assertEqual([int(r["start_sample"]) for r in clip[0][::33]], starts)
        for full_rows, clip_rows in zip(full[:2], clip[:2]):
            expected = [dict(row, frame=str(int(row["frame"]) - 6)) for row in full_rows
                        if 6 <= int(row["frame"]) < 18]
            self.assertEqual(clip_rows, expected)
        self.assertEqual(clip[2], [row[6:18] for row in full[2]])

    def test_nanosecond_boundaries_at_44100_hz(self):
        self.source.write_bytes(wav(fmt(rate=44100), pcm([8192] * 3200)))
        # Binary double precision can round 0.07 * 44100 up to the next
        # representable number after 3087. The exact product is 3087.
        for start, end, first, stop in [
            ("0.069999999", "0.070362811", 3087, 3103),
            ("0.070000000", "0.070362812", 3087, 3104),
            ("0.070000001", "0.070362812", 3088, 3104),
            ("0.0696", "0.07", 3070, 3087),
        ]:
            with self.subTest(start=start, end=end):
                bins, peaks, _ = self.export("--start-s", start, "--end-s", end, size=16, hop=1)
                starts = list(range(first, stop - 16 + 1))
                for rows in (bins[::9], peaks):
                    self.assertEqual([int(r["start_sample"]) for r in rows], starts)
                    for frame, row in enumerate(rows):
                        self.assertEqual(int(row["frame"]), frame)
                        self.assertAlmostEqual(float(row["time_s"]), (starts[frame] + 8) / 44100,
                                               delta=1e-10)

    def test_short_clip_uses_only_selected_samples(self):
        samples = [32767] * 24 + [16384] * 9 + [32767] * 50
        self.source.write_bytes(wav(fmt(), pcm(samples)))
        bins, _, image = self.export("--start-s", "0.003", "--end-s", "0.004125",
                                     size=16, hop=1)
        self.assertEqual((len(bins), len(image), len(image[0])), (9, 9, 1))
        self.assertEqual(int(bins[0]["start_sample"]), 24)
        # The first nine periodic Hann weights sum to 4.5. The samples
        # after the selected interval are loud, but must be replaced by zero.
        self.assertAlmostEqual(float(bins[0]["amplitude"]), 0.5 * 4.5 / 8, delta=1e-10)
        # One selected sample is valid. Only Hann's zero at n=0 touches it.
        bins, peaks, _ = self.export("--start-s", "0.004125", "--end-s", "0.004126",
                                     size=16, hop=1)
        self.assertEqual(len(bins), 9)
        self.assertTrue(all(float(r["amplitude"]) == 0 for r in bins))
        self.assertEqual(peaks, [])

    def test_end_clamps_to_duration(self):
        self.source.write_bytes(wav(fmt(), pcm([8192] * 95)))
        clipped = self.export("--start-s", "0.005", "--end-s", "1000", size=32, hop=11)
        self.assertEqual(clipped, self.export("--start-s", "0.005", size=32, hop=11))
        self.assertEqual([int(r["start_sample"]) for r in clipped[1]], [40, 51, 62])
        early = self.export("--end-s", "0.004", size=32, hop=11)
        self.assertEqual([int(r["start_sample"]) for r in early[1]], [0])

    def test_sparse_seek_beyond_two_gib(self):
        # Check sparse support before creating a large logical file. The
        # only data written are a WAV header, a probe byte and 16 samples.
        first = 2147483656
        data_size = first + 16
        with self.source.open("wb", buffering=0) as f:
            f.seek(1 << 20)
            f.write(b"\0")
            f.flush()
            blocks = getattr(os.fstat(f.fileno()), "st_blocks", None)
            if blocks is None or blocks * 512 >= (1 << 20):
                self.skipTest("filesystem does not support sparse files")
            f.seek(0)
            f.write(b"RIFF" + struct.pack("<I", 36 + data_size) + b"WAVE")
            f.write(fmt(bits=8, rate=100) + b"data" + struct.pack("<I", data_size))
            try:
                f.seek(first, os.SEEK_CUR)
                f.write(b"\xc0" * 16)
                f.flush()
            except OSError as error:
                if error.errno in (errno.EFBIG, errno.EOVERFLOW):
                    self.skipTest("file size limit prevents a large seek")
                raise
        # Binary double parsing can lose this final nanosecond entirely.
        bins, peaks, _ = self.export("--start-s", "21474836.550000001", size=16)
        self.assertEqual([int(r["start_sample"]) for r in peaks], [first])
        self.assertEqual(int(bins[0]["frame"]), 0)
        self.assertAlmostEqual(float(bins[0]["time_s"]), (first + 8) / 100, delta=1e-8)
        self.assertAlmostEqual(float(bins[0]["amplitude"]), 0.5, delta=1e-10)

    def test_joint_selection_crops_png_and_preserves_bins(self):
        samples = [0] * 64 + tone(5) + tone(19) + [0] * 64
        self.source.write_bytes(wav(fmt(), pcm(samples)))
        _, _, full = self.export(hop=64)
        args = ("--start-s", "0.008", "--end-s", "0.024", "--min-hz", 625, "--max-hz", 2375)
        bins, peaks, image = self.export(*args, hop=64)
        self.assertEqual([int(r["bin"]) for r in bins], list(range(5, 20)) * 2)
        self.assertEqual([float(r["frequency_hz"]) for r in bins],
                         [k * 125 for k in range(5, 20)] * 2)
        self.assertEqual([(r["frame"], r["bin"], r["rank"]) for r in peaks],
                         [("0", "5", "1"), ("1", "19", "1")])
        self.assertEqual(image, [row[1:3] for row in full[32 - 19:32 - 5 + 1]])
        for column, expected_row in [(0, 14), (1, 0)]:
            levels = [sum(row[column]) for row in image]
            self.assertEqual(levels.index(max(levels)), expected_row)
        compressed = self.export(*args, "--max-width", 1, "--max-height", 3, hop=64)
        self.assertEqual(compressed[:2], (bins, peaks))
        self.assertEqual(compressed[2], [[image[0][1]], [image[7][0]], [image[-1][0]]])

    def test_fractional_bin_and_no_artificial_band_edge_maxima(self):
        self.source.write_bytes(wav(fmt(rate=44100), pcm(tone(5))))
        hz = "3445.3125"  # bin 5 at 44100 Hz, N=64
        bins, peaks, image = self.export("--min-hz", hz, "--max-hz", hz)
        self.assertEqual([int(r["bin"]) for r in bins], [5])
        self.assertEqual([int(r["bin"]) for r in peaks], [5])
        self.assertEqual((len(image), len(image[0])), (1, 1))
        above = repr(math.nextafter(float(hz), math.inf))
        below = repr(math.nextafter(float(hz), -math.inf))
        for args, expected in [(("--min-hz", above), range(6, 33)),
                               (("--max-hz", below), range(5)),
                               (("--min-hz", "4134.375", "--max-hz", "4134.375"), [6])]:
            with self.subTest(args=args):
                bins, peaks, image = self.export(*args)
                self.assertEqual([int(r["bin"]) for r in bins], list(expected))
                self.assertEqual(len(image), len(expected))
                self.assertGreater(max(float(r["amplitude"]) for r in bins), 0.3)
                self.assertEqual(peaks, [])

    def test_top_applies_after_band_filtering(self):
        components = [(4, 16384), (10, 8192), (16, 4096)]
        samples = [round(sum(a * math.cos(math.tau * k * j / 64) for k, a in components))
                   for j in range(64)]
        self.source.write_bytes(wav(fmt(), pcm(samples)))
        for top in (1, 2):
            with self.subTest(top=top):
                _, peaks, _ = self.export("--min-hz", 1000, "--max-hz", 2250, "--top", top)
                self.assertEqual([(int(r["bin"]), int(r["rank"])) for r in peaks],
                                 [(10, 1), (16, 2)][:top])

    def test_dc_and_nyquist_ties_stay_at_physical_endpoints(self):
        self.source.write_bytes(wav(fmt(), pcm([24576, 8192] * 32)))
        for hz, k in [(0, 0), (4000, 32)]:
            with self.subTest(hz=hz):
                _, peaks, _ = self.export("--min-hz", hz, "--max-hz", hz)
                self.assertEqual([int(r["bin"]) for r in peaks], [k])
        _, peaks, _ = self.export("--min-hz", 125, "--max-hz", 3875)
        self.assertEqual(peaks, [])

    def test_invalid_selections_are_usage_errors_without_outputs(self):
        self.source.write_bytes(wav(fmt(), pcm(tone(5))))
        for args in [
            ("--start-s", "-1"), ("--start-s", "0.0000000001"), ("--end-s", "nan"),
            ("--start-s", "inf"), ("--end-s", "0"), ("--start-s", "0.008"),
            ("--start-s", "0.0081"), ("--start-s", "0.004", "--end-s", "0.003"),
            ("--start-s", "0.003000001", "--end-s", "0.003000002"),
            ("--min-hz", "-1"), ("--max-hz", "-0.1"), ("--min-hz", "nan"),
            ("--max-hz", "inf"), ("--min-hz", "4000.01"), ("--max-hz", "4000.01"),
            ("--min-hz", "250", "--max-hz", "125"),
            ("--min-hz", "125.000001", "--max-hz", "249.999999"),
            ("--min-hz", "126", "--max-hz", "126"),
        ]:
            with self.subTest(args=args):
                self.export(*args, invalid=True)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
