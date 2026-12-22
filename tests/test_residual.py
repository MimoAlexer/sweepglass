"""Verify the signed PCM32 residual after each operand has been quantized."""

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


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
RATE = 8192
LOW, HIGH = -(1 << 31), (1 << 31) - 1


def clamp(x):
    return max(LOW, min(HIGH, x))


def ratio(numerator, denominator):
    whole, rem = divmod(abs(numerator), denominator)
    whole += int(2 * rem >= denominator)
    return clamp(whole if numerator >= 0 else -whole)


def selected(channels, mode, pair, bits):
    shift = 32 - bits
    if mode in ("mid", "side"):
        a, b = pair or (1, 2)
        sign = 1 if mode == "mid" else -1
        return [ratio((x + sign * y) << shift, 2)
                for x, y in zip(channels[a - 1], channels[b - 1])]
    if mode == "mix":
        return [ratio(sum(frame) << shift, len(frame)) for frame in zip(*channels)]
    return [x << shift for x in channels[mode - 1]]


class ResidualTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="sweepglass residual ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def write(self, name, channels, bits):
        data = b"".join((v + (128 if bits == 8 else 0)).to_bytes(
            bits // 8, "little", signed=bits != 8) for frame in zip(*channels) for v in frame)
        path = self.root / name
        with wave.open(str(path), "wb") as stream:
            stream.setparams((len(channels), bits // 8, RATE, len(channels[0]), "NONE", "pcm"))
            stream.writeframes(data)
        return path

    def read(self, path, size):
        data = path.read_bytes()
        self.assertEqual(len(data), 44 + 4 * size)
        self.assertEqual(struct.unpack_from("<4sI4s4sIHHIIHH4sI", data),
                         (b"RIFF", 36 + 4 * size, b"WAVE", b"fmt ", 16, 1, 1,
                          RATE, 4 * RATE, 4, 32, b"data", 4 * size))
        return list(struct.unpack_from(f"<{size}i", data, 44))

    def check(self, channels, *, mode="mix", pair=None, bits=32, start=0, end=None,
              m=16, n=16, hop=5, options=()):
        source = self.write("input.wav", channels, bits)
        end = len(channels[0]) if end is None else end
        size = end - start
        base = [BINARY, source, "--force", "--channel", mode,
                "--start-sample", start, "--end-sample", end,
                "--window", m, "--fft", n, "--hop", hop]
        if pair:
            base.extend(["--pair", f"{pair[0]},{pair[1]}"])

        def run(*args):
            result = subprocess.run(list(map(str, [*base, *args])), cwd=self.root, timeout=20,
                                    text=True, capture_output=True)
            self.assertEqual(result.returncode, 0, f"{result.args!r}\n{result.stderr}")
            return result.stdout

        dry_path, band_path, residual_path = [self.root / name for name in
                                             ("original.wav", "band.wav", "difference.wav")]
        run("--audio", dry_path)
        band_report = run("--band-audio", band_path, *options)
        dry = self.read(dry_path, size)
        band = self.read(band_path, size)
        self.assertEqual(dry, selected(channels, mode, pair, bits)[start:end])
        differences = [a - b for a, b in zip(dry, band)]
        clipped = [i for i, d in enumerate(differences) if not LOW <= d <= HIGH]
        expected = [clamp(d) for d in differences]
        solo = run("--residual-audio", residual_path, *options)
        residual = self.read(residual_path, size)
        self.assertEqual(residual, expected)
        for i, d in enumerate(differences):
            if LOW <= d <= HIGH:
                self.assertEqual(band[i] + residual[i], dry[i], i)
        both = run("--audio", "dry2.wav", "--band-audio", "band2.wav", "--residual-audio",
                   "delta2.wav", *options)
        for report in (solo, both):
            counts = re.findall(r"Residual PCM32, (\d+) samples?, (\d+) clipped samples? -> ", report)
            self.assertEqual(counts, [(str(size), str(len(clipped)))], report)
        for old, name in ((dry_path, "dry2.wav"), (band_path, "band2.wav"),
                          (residual_path, "delta2.wav")):
            self.assertEqual(old.read_bytes(), (self.root / name).read_bytes())
        return band, residual, clipped, band_report

    def test_full_band_bypass_and_half_codes_before_gain_subtraction(self):
        pairs = [(HIGH, LOW), (LOW, HIGH), (3, 0), (-3, 0), (1, 0), (-1, 0), (0, 1)] * 6
        channels = list(zip(*pairs))
        for mode in ("mid", "side"):
            with self.subTest(mode=mode):
                _, residual, clipped, _ = self.check(channels, mode=mode, n=32, hop=7)
                self.assertEqual(residual, [0] * len(pairs))
                self.assertEqual(clipped, [])
                band, residual, _, _ = self.check(channels, mode=mode, n=32, hop=7,
                                                   options=("--band-gain-db", -5))
                # Half-code source samples round away from zero, attenuated ones round to zero.
                self.assertEqual(band[4:6], [0, 0])
                self.assertEqual(residual[4:6], [1, -1])

    def test_residual_overflow_in_both_directions(self):
        x = [HIGH] * 16 + [0] * 16 + [LOW] * 16
        x[8], x[40] = LOW, HIGH
        band, residual, clipped, _ = self.check([x], hop=8, options=("--max-hz", 0))
        # At the Hann centers the DC terms are (7*HIGH+LOW)/16 and (7*LOW+HIGH)/16.
        self.assertEqual((band[8], band[40]), (805306368, -805306368))
        self.assertEqual((residual[8], residual[40]), (LOW, HIGH))
        self.assertEqual(clipped, [8, 40])
        _, _, single, _ = self.check([x[:16]], hop=8, options=("--max-hz", 0))
        self.assertEqual(single, [8])

    def test_saturated_band_samples_are_subtracted_after_saturation(self):
        x = ([HIGH] * 8 + [LOW] * 8) * 6
        for i in range(3, len(x), 8):
            x[i] = int(.96 * x[i])
        band, residual, clipped, report = self.check([x], hop=4, options=("--max-hz", 1024))
        self.assertIn("48 clipped samples", report)
        self.assertEqual(clipped, [])
        self.assertEqual((band[3], band[11]), (HIGH, LOW))
        self.assertEqual((residual[3], residual[11]), (x[3] - HIGH, x[11] - LOW))

    def test_cropped_multichannel_mix_side_and_non_divisor_hop(self):
        rng = random.Random(612)
        channels = [[rng.randrange(-6500000, 6500000) for _ in range(229)] for _ in range(4)]
        for mode, pair in (("mix", None), (4, None), ("side", (4, 2)), ("mid", (2, 3))):
            with self.subTest(mode=mode, pair=pair):
                self.check(channels, bits=24, mode=mode, pair=pair, start=19, end=177,
                           m=32, n=64, hop=13, options=("--min-hz", 320, "--max-hz", 2260,
                                                        "--band-gain-db", -2.1))

    def test_unsigned_single_sample_and_short_padded_clips(self):
        x = [-128] * 8 + [64, -64, 13, 127, -128, 0, 23, -7] + [127] * 16
        for length in (1, 3, 8):
            with self.subTest(length=length):
                band, residual, _, _ = self.check([x], bits=8, start=8, end=8 + length,
                                                   n=64, hop=7, options=("--min-hz", 1024,
                                                                          "--max-hz", 1024))
                if length == 1:
                    # One interior bin retains two of 64 Fourier coefficients.
                    self.assertEqual(band, [1 << 25])
                    self.assertEqual(residual, [(1 << 30) - (1 << 25)])

    def test_partial_noise_subtraction_against_impulse_reference(self):
        reference = [0] * 8 + [8192] + [0] * 7
        source = reference + [16384] + [-32768] * 13
        external = self.write("separate.wav", [reference], 16)
        for options in (("--noise-range", "0:16"),
                        ("--noise-file", external, "--noise-estimator", "robust")):
            with self.subTest(mode=options[0]):
                band, residual, _, _ = self.check([source], bits=16, start=16, end=17,
                                                   n=32, hop=8, options=options)
                expected = math.floor((1 << 30) * math.sqrt(.75) + .5)
                self.assertEqual(band, [expected])
                self.assertEqual(residual, [(1 << 30) - expected])

    def test_reduced_narrow_band_across_streaming_blocks(self):
        rng = random.Random(812)
        x = [rng.randint(-3000, 3000) for _ in range(611)]
        x += [rng.randint(-27000, 27000) for _ in range(8404)]
        self.check([x], bits=16, start=619, end=8997, n=128, m=64, hop=23,
                   options=("--noise-range", "13:591", "--noise-estimator", "robust",
                            "--noise-factor", .8, "--reduction-db", 15,
                            "--band-gain-db", -1.5, "--min-hz", 443, "--max-hz", 2777))


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
