"""Black-box tests of the monophonic pitch CSV. Requires only Python 3.9+."""

import csv
import io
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
HEADER = "frame,start_sample,time_s,pitch_hz,clarity,note,cents".split(",")


def tone(hz, rate, count, level=.55, phase=0.0, bias=0.0):
    return [round(32768 * (bias + level * math.sin(math.tau * hz * i / rate + phase)))
            for i in range(count)]


def rows(data):
    return csv.DictReader(io.StringIO(data.decode("utf-8")))


class PitchTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="sweepglass pitch ")
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.source = self.root / "input signal.wav"

    def write(self, samples, rate=8192, right=None):
        if right is not None:
            self.assertEqual(len(samples), len(right))
            samples = [s for pair in zip(samples, right) for s in pair]
        with wave.open(str(self.source), "wb") as out:
            out.setnchannels(1 if right is None else 2)
            out.setsampwidth(2)
            out.setframerate(rate)
            out.writeframes(struct.pack(f"<{len(samples)}h", *samples))

    def invoke(self, *args, size=2048, hop=None, code=0):
        cmd = [BINARY, self.source, "--fft", size, "--hop", hop or size, *args]
        result = subprocess.run(list(map(str, cmd)), cwd=self.root, capture_output=True,
                                text=True, timeout=20)
        self.assertEqual(result.returncode, code, f"{result.args!r}\n{result.stderr}")
        if code:
            self.assertTrue(result.stderr.strip())

    def export(self, *args, size=2048, hop=None):
        with tempfile.TemporaryDirectory(dir=self.root) as folder:
            target = Path(folder) / "pitch.csv"
            self.invoke("--pitch", target, *args, size=size, hop=hop)
            data = target.read_bytes()
            reader = rows(data)
            self.assertEqual(reader.fieldnames, HEADER)
            result = list(reader)
            self.assertEqual([int(r["frame"]) for r in result], list(range(len(result))))
            return result, data

    def blank(self, row):
        self.assertEqual([row[key] for key in HEADER[3:]], [""] * 4)

    def check_note(self, row, midi, name, cents=0.0):
        self.assertEqual(row["note"], name)
        clarity = float(row["clarity"])
        self.assertTrue(.8 <= clarity <= 1.0, row)
        target = 440 * 2 ** ((midi - 69) / 12)
        measured = 1200 * math.log2(float(row["pitch_hz"]) / target)
        self.assertAlmostEqual(measured, cents, delta=3.0)
        self.assertAlmostEqual(float(row["cents"]), measured, delta=.001)
        self.assertLessEqual(abs(float(row["cents"])), 50)

    def test_notes_detuning_rates_and_phases(self):
        for rate, size, midi, name, cents in [
            (8000, 1024, 45, "A2", -23.0),
            (11025, 2048, 59, "B3", 38.75),
            (22050, 2048, 72, "C5", -7.5),
            (44100, 2048, 69, "A4", 0.0),
            (48000, 4096, 61, "C#4", 27.25),
            (96000, 4096, 78, "F#5", -31.5),
        ]:
            with self.subTest(rate=rate, note=name, cents=cents):
                hz = 440 * 2 ** ((midi - 69 + cents / 100) / 12)
                phases = (0.0, .43, 1.57, 2.18)
                self.write([x for p in phases for x in tone(hz, rate, size, phase=p)], rate)
                found, _ = self.export(size=size)
                self.assertEqual(len(found), len(phases))
                for row in found:
                    self.check_note(row, midi, name, cents)

    def test_strong_second_harmonic_is_not_the_fundamental(self):
        # Both tones are bin-centered. The strongest spectral peak is A4,
        # but the composite waveform repeats at the period of A3.
        a = tone(220, 8192, 2048, level=.33, phase=.27)
        b = tone(440, 8192, 2048, level=.60, phase=1.1)
        self.write([x + y for x, y in zip(a, b)])
        peaks = self.root / "peaks.csv"
        found, _ = self.export("--peaks", peaks, "--top", 1)
        self.assertEqual([float(r["frequency_hz"]) for r in rows(peaks.read_bytes())], [440])
        self.assertEqual(len(found), 1)
        self.check_note(found[0], 57, "A3")

    def test_bias_and_low_level(self):
        samples = tone(440, 8192, 2048, level=.45, phase=.41, bias=.08)
        samples += tone(440, 8192, 2048, level=.015625, phase=.63, bias=.25)
        self.write(samples)
        found, _ = self.export()
        self.assertEqual(len(found), 2)
        for row in found:
            self.check_note(row, 69, "A4")

    def test_unvoiced_frames_are_retained(self):
        rng = random.Random(771)
        size = 2048
        samples = [0] * size + tone(440, 8192, size) + [16384] * size
        samples += [rng.randrange(-18000, 18000) for _ in range(size)]
        samples += tone(220, 8192, size) + [0] * size
        self.write(samples)
        features = self.root / "features.csv"
        found, _ = self.export("--features", features)
        self.assertEqual(len(found), 6)
        grid = lambda records: [tuple(row[k] for k in HEADER[:3]) for row in records]
        self.assertEqual(grid(found), grid(rows(features.read_bytes())))
        for j in (0, 2, 3, 5):
            self.blank(found[j])
        self.check_note(found[1], 69, "A4")
        self.check_note(found[4], 57, "A3")

    def test_padded_input_and_short_selection(self):
        self.write(tone(440, 8192, 2047))
        found, _ = self.export()
        self.assertEqual(len(found), 1)
        self.blank(found[0])
        self.write(tone(440, 8192, 4096))
        found, _ = self.export("--start-s", ".375", "--end-s", ".4")
        self.assertEqual(len(found), 1)
        self.assertEqual(int(found[0]["start_sample"]), 3072)
        self.blank(found[0])

    def test_stereo_cancellation_and_channel_selection(self):
        left = tone(440, 8192, 2048, phase=.3)
        self.write(left, right=[-x for x in left])
        mixed, _ = self.export()
        self.assertEqual(len(mixed), 1)
        self.blank(mixed[0])
        for channel in (1, 2):
            found, _ = self.export("--channel", channel)
            self.assertEqual(len(found), 1)
            self.check_note(found[0], 69, "A4")

    def test_selected_time_grid_and_independence_from_spectral_options(self):
        self.write(tone(220, 8192, 4096))
        clip = ("--start-s", ".03125", "--end-s", ".46875")
        base, original = self.export(*clip, size=1024, hop=181)
        # This band omits the fundamental. The pitch CSV must remain
        # byte-identical even when every other export is requested.
        features = self.root / "features.csv"
        peaks = self.root / "peaks.csv"
        args = (*clip, "--min-hz", 1300, "--max-hz", 1900, "--floor-db", -6,
                "--features", features, "--peaks", peaks, "--tracks", "tracks.csv",
                "--refine", "--top", 1, "--png", "raw.png", "--plot", "chart.svg",
                "--log-frequency", "--spectrum", "bins.csv")
        found, combined = self.export(*args, size=1024, hop=181)
        self.assertEqual(combined, original)
        self.assertEqual(list(rows(peaks.read_bytes())), [])
        starts = list(range(256, 3840 - 1024 + 1, 181))
        self.assertEqual([int(r["start_sample"]) for r in base], starts)
        feature_rows = list(rows(features.read_bytes()))
        self.assertEqual(len(feature_rows), len(found))
        for start, row, feature in zip(starts, found, feature_rows):
            self.assertEqual([row[k] for k in HEADER[:3]], [feature[k] for k in HEADER[:3]])
            self.assertAlmostEqual(float(row["time_s"]), (start + 512) / 8192, delta=1e-10)
            self.check_note(row, 57, "A3")

    def test_pitch_limits_respect_sample_rate_and_fft_size(self):
        for rate, size in [(8000, 1024), (44100, 2048), (48000, 4096)]:
            with self.subTest(rate=rate, size=size):
                self.write(tone(220, rate, size), rate)
                low, high = 2 * rate / size, rate / 4
                default, data = self.export(size=size)
                self.check_note(default[0], 57, "A3")
                _, explicit = self.export("--pitch-low", low, "--pitch-high", high,
                                          "--pitch-threshold", .8, size=size)
                self.assertEqual(data, explicit)
                for option, value in [("--pitch-low", low - .001), ("--pitch-high", high + .001)]:
                    self.invoke("--pitch", "invalid.csv", option, value, size=size, code=2)
                    self.assertFalse((self.root / "invalid.csv").exists())
                for low, high in [(140, 155), (350, 500)]:
                    found, _ = self.export("--pitch-low", low, "--pitch-high", high, size=size)
                    self.assertEqual(len(found), 1)
                    self.blank(found[0])

    def test_threshold_controls_noisy_tone(self):
        rng = random.Random(568)
        samples = [x + rng.randrange(-6553, 6554) for x in tone(256, 8192, 2048, level=.45)]
        self.write(samples)
        bounds = ("--pitch-low", 200, "--pitch-high", 330)
        loose, _ = self.export(*bounds, "--pitch-threshold", 0)
        self.assertEqual(len(loose), 1)
        self.assertTrue(.8 <= float(loose[0]["clarity"]) < .98)
        self.assertAlmostEqual(float(loose[0]["pitch_hz"]), 256, delta=2)
        for threshold in (.98, 1):
            strict, _ = self.export(*bounds, "--pitch-threshold", threshold)
            self.assertEqual(len(strict), 1)
            self.blank(strict[0])

    def test_invalid_options_do_not_write(self):
        self.write(tone(440, 8192, 2048))
        invalid = [("--pitch",), ("--pitch", "p", "--pitch", "q"),
                   ("--inspect", "--pitch", "p"),
                   ("--pitch", "p", "--pitch-low", 440, "--pitch-high", 440),
                   ("--pitch", "p", "--pitch-low", 500, "--pitch-high", 440)]
        for option in ("--pitch-low", "--pitch-high", "--pitch-threshold"):
            invalid.append(("--features", "f", option, .8 if option == "--pitch-threshold" else 440))
            for value in ("nan", "-inf", "-.001", "12Hz"):
                invalid.append(("--pitch", "p", option, value))
        invalid.append(("--pitch", "p", "--pitch-threshold", "1.001"))
        for args in invalid:
            with self.subTest(args=args):
                self.invoke(*args, code=2)
                self.assertEqual(list(self.root.iterdir()), [self.source])

    def test_output_collisions_and_overwrite(self):
        self.write(tone(220, 8192, 2048))
        original = self.source.read_bytes()
        self.invoke("--pitch", self.source, "--force", code=1)
        self.assertEqual(self.source.read_bytes(), original)
        for option in ("--peaks", "--features", "--tracks", "--spectrum", "--plot", "--png"):
            with self.subTest(option=option):
                self.invoke("--pitch", "same", option, "./same", "--force", code=1)
                self.assertEqual(list(self.root.iterdir()), [self.source])
        old = self.root / "old.csv"
        old.write_bytes(b"previous pitch results")
        self.invoke("--pitch", old, "--features", "new.csv", code=1)
        self.assertEqual(old.read_bytes(), b"previous pitch results")
        self.assertFalse((self.root / "new.csv").exists())
        self.invoke("--pitch", old, "--force")
        self.assertEqual(rows(old.read_bytes()).fieldnames, HEADER)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
