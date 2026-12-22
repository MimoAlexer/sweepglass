"""Check read-only analysis plans against the native exporter and real files."""

import errno
import json
import os
from pathlib import Path
import random
import struct
import subprocess
import sys
import tempfile
import unittest

if __package__:
    from .test_cli import chunk, fmt, pcm, read_csv, read_rgb, wav
else:
    from test_cli import chunk, fmt, pcm, read_csv, read_rgb, wav


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
LIMIT_WIDTH = 1 << 20
LIMIT_PIXELS = 128 << 20


def unique_object(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate JSON key")
    return obj


def invalid_number(text):
    raise ValueError(f"non-JSON numeric literal {text}")


class InspectTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="sweepglass inspect ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / 'private_capture_5x "test".wav'
        rng = random.Random(51)
        data = [rng.randrange(-(1 << 22), 1 << 22) for _ in range(287 * 2)]
        self.source.write_bytes(wav(fmt(24, 2), pcm(data, 24)))

    def snapshot(self):
        # Include directory changes so even transient output staging is visible
        # on filesystems with fine-grained timestamps. Never load a sparse file.
        def info(path):
            st = path.stat()
            return st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns
        return info(self.root), {p.name: info(p) for p in self.root.iterdir()}

    def inspect(self, *options, code=0):
        before = self.snapshot()
        command = [BINARY, self.source, "--inspect", *options]
        result = subprocess.run(list(map(str, command)), cwd=self.root, capture_output=True,
                                text=True, timeout=12)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(result.returncode, code, f"{result.args!r}\n{result.stderr}")
        if code:
            self.assertEqual(result.stdout, "")
            self.assertTrue(result.stderr.strip())
            return
        self.assertEqual(result.stderr, "")
        self.assertNotIn(self.root.name, result.stdout)
        self.assertNotIn("private_capture_5x", result.stdout)
        plan = json.loads(result.stdout, object_pairs_hook=unique_object, parse_constant=invalid_number)
        self.assertEqual(set(plan), {"version", "input", "pair", "selection", "stft", "csv", "loudness", "matrices", "feature_matrix", "image", "mel_image", "chroma_image", "waveform", "audio", "float_audio", "aligned_audio", "band_audio"})
        self.assertIsInstance(plan["image"]["fits_limits"], bool)
        self.assertEqual(plan["image"]["limit_width"], LIMIT_WIDTH)
        self.assertEqual(plan["image"]["limit_pixels"], LIMIT_PIXELS)
        return plan

    def compare_exports(self, *options):
        plan = self.inspect(*options)
        bins = self.root / "bins.csv"
        features = self.root / "features.csv"
        peaks = self.root / "peaks.csv"
        png = self.root / "preview.png"
        command = [BINARY, self.source, *options, "--png", png, "--spectrum", bins,
                   "--features", features, "--peaks", peaks, "--quiet"]
        result = subprocess.run(list(map(str, command)), cwd=self.root,
                                capture_output=True, text=True, timeout=12)
        self.assertEqual(result.returncode, 0, result.stderr)
        spectrum = read_csv(bins)[1]
        frames = read_csv(features)[1]
        pixels = read_rgb(self, png)
        self.assertEqual(len(spectrum), plan["csv"]["spectrum_rows"])
        self.assertEqual(len(frames), plan["csv"]["feature_rows"])
        self.assertEqual(len(frames), plan["csv"]["pitch_rows"])
        self.assertLessEqual(len(read_csv(peaks)[1]), plan["csv"]["peak_rows_upper_bound"])
        self.assertEqual((len(pixels[0]), len(pixels)),
                         (plan["image"]["width"], plan["image"]["height"]))
        self.assertEqual(len(pixels[0]) * len(pixels), plan["image"]["pixel_count"])
        self.assertTrue(plan["image"]["fits_limits"])
        stft = plan["stft"]
        region = plan["selection"]
        self.assertEqual(len(frames), stft["frames"])
        self.assertEqual(len(spectrum), len(frames) * stft["bins"])
        self.assertEqual(float(frames[0]["time_s"]), stft["first_center_s"])
        self.assertEqual(float(frames[-1]["time_s"]), stft["last_center_s"])
        self.assertEqual(stft["window_samples"] - int(frames[0]["valid_samples"]), stft["padded_samples"])
        last_stop = int(frames[-1]["start_sample"]) + int(frames[-1]["valid_samples"])
        self.assertEqual(region["end_sample_exclusive"] - last_stop, stft["ignored_tail_samples"])
        self.assertEqual(int(frames[0]["start_sample"]), region["start_sample"])
        for row, side, bound in ((spectrum[0], "first_bin", "minimum_hz"),
                                 (spectrum[-1], "last_bin", "maximum_hz")):
            self.assertEqual(int(row["bin"]), region[side])
            self.assertEqual(float(row["frequency_hz"]), region[bound])
        return plan

    def test_default_json_and_source_independence(self):
        plan = self.inspect()
        version = subprocess.check_output([BINARY, "--version"], text=True, timeout=10).split()[-1]
        self.assertEqual(plan["version"], version)
        self.assertEqual(plan["input"], {
            "container": "RIFF", "sample_rate_hz": 8000, "bits_per_sample": 24, "channels": 2,
            "valid_bits_per_sample": 24, "channel_mask": 0, "speakers": None,
            "cue_count": 0, "samples_per_channel": 287, "duration_s": 287 / 8000,
        })
        self.assertEqual(plan["selection"], {
            "channel": "mix", "start_sample": 0, "end_sample_exclusive": 287, "samples": 287,
            "first_bin": 0, "last_bin": 1024, "minimum_hz": 0, "maximum_hz": 4000,
        })
        self.assertEqual(plan["stft"], {
            "window": "periodic_hann", "window_samples": 2048, "zero_padding_per_frame": 0,
            "fft": 2048, "hop": 512, "bin_hz": 8000 / 2048,
            "hop_s": 512 / 8000, "frames": 1, "bins": 1025, "first_center_s": 1024 / 8000,
            "last_center_s": 1024 / 8000, "padded_samples": 1761, "ignored_tail_samples": 0,
        })
        self.assertEqual(plan["band_audio"], {"fits_limits": True, "synthesis_frames": 0})
        self.assertEqual(plan["csv"], {
            "cue_rows": 0, "spectrum_rows": 1025, "psd_rows": 1025, "band_rows": 29, "mel_rows": 40, "mel_empty_bands": 0,
            "mfcc_rows": 1, "mfcc_delta_rows": 1, "delta_radius": 2,
            "mfcc_coefficients": 13, "mfcc_floor_db": -100, "feature_rows": 1, "triad_rows": 1, "triad_db": -50,
            "chroma_rows": 1, "pitch_rows": 1, "stereo_rows": 1, "delay_rows": 1,
            "coherence_rows": 1025, "channel_stats_rows": 2, "true_peak_rows": 2, "envelope_rows": 287, "event_rows_upper_bound": 1,
            "note_rows_upper_bound": 0, "chord_rows_upper_bound": 0, "flux_rows": 1, "onset_rows_upper_bound": 0, "harmonic_rows": None, "peak_rows_upper_bound": 5,
        })
        self.assertEqual(plan["image"], {
            "floor_db": -90, "ceiling_db": 0, "scale": "linear", "first_bin": 0, "last_bin": 1024,
            "width": 1, "height": 1025, "pixel_count": 1025, "fits_limits": True,
            "limit_width": LIMIT_WIDTH, "limit_pixels": LIMIT_PIXELS,
        })
        # A different filename and silent payload with identical geometry
        # must not affect the plan.
        self.source = self.root / "other.wav"
        self.source.write_bytes(wav(fmt(24, 2), pcm([0] * (287 * 2), 24)))
        self.assertEqual(self.inspect(), plan)

    def test_clipped_pooled_plan_matches_exports(self):
        plan = self.compare_exports("--channel", 2, "--fft", 64, "--hop", 15, "--top", 27,
                                    "--start-s", ".002000001", "--end-s", ".028625",
                                    "--min-hz", 251, "--max-hz", 1375,
                                    "--max-width", 4, "--max-height", 3)
        self.assertEqual(plan["selection"], {
            "channel": "2", "start_sample": 17, "end_sample_exclusive": 229, "samples": 212,
            "first_bin": 3, "last_bin": 11, "minimum_hz": 375, "maximum_hz": 1375,
        })
        self.assertEqual(plan["stft"]["frames"], 10)
        self.assertEqual(plan["stft"]["ignored_tail_samples"], 13)
        self.assertEqual(plan["stft"]["padded_samples"], 0)
        self.assertEqual(plan["image"]["pixel_count"], 12)
        self.assertEqual(plan["band_audio"], {"fits_limits": True, "synthesis_frames": 19})
        self.assertEqual(plan["csv"], {
            "cue_rows": 0, "spectrum_rows": 90, "psd_rows": 9, "band_rows": 6, "mel_rows": 400, "mel_empty_bands": 26,
            "mfcc_rows": 10, "mfcc_delta_rows": 10, "delta_radius": 2,
            "mfcc_coefficients": 13, "mfcc_floor_db": -100, "feature_rows": 10, "triad_rows": 10, "triad_db": -50,
            "chroma_rows": 10, "pitch_rows": 10, "stereo_rows": 10, "delay_rows": 10,
            "coherence_rows": 9, "channel_stats_rows": 2, "true_peak_rows": 2, "envelope_rows": 212, "event_rows_upper_bound": 5,
            "note_rows_upper_bound": 5, "chord_rows_upper_bound": 5, "flux_rows": 10, "onset_rows_upper_bound": 3, "harmonic_rows": None, "peak_rows_upper_bound": 50,
        })

    def test_padded_logarithmic_plan_keeps_dc_in_csv(self):
        plan = self.compare_exports("--fft", 64, "--top", 2, "--start-s", ".034",
                                    "--end-s", 99, "--max-hz", 2000, "--log-frequency",
                                    "--max-width", 20, "--max-height", 30)
        self.assertEqual(plan["selection"]["samples"], 15)
        self.assertEqual(plan["selection"]["first_bin"], 0)
        self.assertEqual(plan["stft"]["padded_samples"], 49)
        self.assertEqual(plan["stft"]["first_center_s"], 304 / 8000)
        self.assertEqual(plan["stft"]["bins"], 17)
        self.assertEqual(plan["image"]["scale"], "logarithmic")
        self.assertEqual(plan["image"]["first_bin"], 1)
        self.assertEqual(plan["image"]["last_bin"], 16)
        self.assertEqual(plan["image"]["height"], 16)
        self.assertEqual(plan["csv"]["peak_rows_upper_bound"], 2)

    def test_peak_upper_bound_for_odd_even_and_single_bin_ranges(self):
        for bins, top, bound in ((1, 12, 1), (6, 12, 3), (7, 12, 4), (7, 2, 2)):
            with self.subTest(bins=bins, top=top):
                plan = self.inspect("--fft", 64, "--hop", 64, "--top", top,
                                    "--min-hz", 125, "--max-hz", 125 * bins)
                self.assertEqual(plan["csv"]["peak_rows_upper_bound"], 4 * bound)

    def test_pixel_limit_is_reported_before_allocation(self):
        # 4096 columns at 32769 bins exceed the pixel budget by one row.
        self.source.write_bytes(wav(fmt(8), chunk(b"data", b"\x80" * (65536 + 4095))))
        args = ("--fft", 65536, "--hop", 1)
        large = self.inspect(*args)
        self.assertFalse(large["image"]["fits_limits"])
        self.assertEqual(large["image"]["pixel_count"], LIMIT_PIXELS + 4096)
        capped = self.inspect(*args, "--max-height", 32768)
        self.assertTrue(capped["image"]["fits_limits"])
        self.assertEqual(capped["image"]["pixel_count"], LIMIT_PIXELS)
        self.assertEqual(capped["csv"], large["csv"])

    def test_width_limit_is_independent_of_pixel_budget(self):
        self.source.write_bytes(wav(fmt(8), chunk(b"data", b"\x80" * (LIMIT_WIDTH + 16))))
        args = ("--fft", 16, "--hop", 1)
        wide = self.inspect(*args)["image"]
        self.assertEqual(wide["width"], LIMIT_WIDTH + 1)
        self.assertLess(wide["pixel_count"], LIMIT_PIXELS)
        self.assertFalse(wide["fits_limits"])
        capped = self.inspect(*args, "--max-width", LIMIT_WIDTH)["image"]
        self.assertEqual(capped["width"], LIMIT_WIDTH)
        self.assertTrue(capped["fits_limits"])

    def test_sparse_long_recording_uses_wide_counts_without_analysis(self):
        # Verify support with a small hole before extending the logical size.
        # A per-frame analysis of this file would require over 2 billion FFTs.
        count = (1 << 31) + 128
        with self.source.open("wb", buffering=0) as stream:
            stream.seek(1 << 20)
            stream.write(b"\0")
            blocks = getattr(os.fstat(stream.fileno()), "st_blocks", None)
            if blocks is None or blocks * 512 >= (1 << 20):
                self.skipTest("sparse files unavailable")
            stream.seek(0)
            stream.write(b"RIFF" + struct.pack("<I", 36 + count) + b"WAVE")
            stream.write(fmt(8) + b"data" + struct.pack("<I", count))
            try:
                stream.truncate(44 + count)
            except OSError as error:
                if error.errno in (errno.EFBIG, errno.EOVERFLOW, errno.ENOSPC):
                    self.skipTest("filesystem size limit prevents this sparse fixture")
                raise
        plan = self.inspect("--fft", 16, "--hop", 1, "--top", 32769)
        frames = count - 15
        self.assertEqual(plan["input"]["samples_per_channel"], count)
        self.assertEqual(plan["stft"]["frames"], frames)
        self.assertEqual(plan["stft"]["last_center_s"], (count - 8) / 8000)
        self.assertEqual(plan["csv"]["spectrum_rows"], frames * 9)
        self.assertEqual(plan["csv"]["peak_rows_upper_bound"], frames * 5)
        self.assertEqual(plan["image"]["pixel_count"], frames * 9)
        self.assertFalse(plan["image"]["fits_limits"])
        self.assertEqual(plan["audio"], {
            "fits_limits": True, "channels": 1, "bits_per_sample": 32, "samples": count,
            "container": "RF64", "data_bytes": 4 * count, "file_bytes": 80 + 4 * count,
        })

    def test_inspection_is_exclusive_and_validates_options(self):
        for flag in ("--png", "--plot", "--features", "--peaks", "--tracks", "--spectrum"):
            with self.subTest(flag=flag):
                self.inspect(flag, self.root / "unwanted", code=2)
        for args in (("--quiet",), ("--force",), ("--inspect",), ("--channel", 3),
                     ("--fft", 96), ("--hop", 0), ("--top", 0), ("--start-s", 99),
                     ("--log-frequency", "--max-hz", 0), ("--max-hz", 4001),
                     ("--fft", 16, "--min-hz", 10, "--max-hz", 20)):
            with self.subTest(args=args):
                self.inspect(*args, code=2)

    def test_missing_or_malformed_input_never_emits_a_plan(self):
        for contents in (b"short", wav(fmt(), pcm([])), wav(fmt(), pcm([0] * 8), b"bad!"),
                         wav(fmt(), pcm([0] * 32))[:-1]):
            with self.subTest(length=len(contents)):
                self.source.write_bytes(contents)
                self.inspect(code=1)
        self.source.unlink()
        self.inspect(code=1)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
