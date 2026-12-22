"""Check the binary64 WAV writer, exact selected signal and numerical readback."""

import math
from pathlib import Path
import random
import struct
import subprocess
import sys
import tempfile
import unittest

if __package__:
    from .test_float_oracle import RATE, chunk, ieee, pcm32, rows
else:
    from test_float_oracle import RATE, chunk, ieee, pcm32, rows


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
GRID = ("--window", 32, "--fft", 64, "--hop", 11, "--min-hz", 340, "--max-hz", 4260)


def integer_source(channels, bits, cues=()):
    width = bits // 8
    stride = len(channels) * width
    fmt = struct.pack("<HHIIHH", 1, len(channels), RATE, RATE * stride, stride, bits)
    data = b"".join((code + (128 if bits == 8 else 0)).to_bytes(width, "little", signed=bits > 8)
                    for frame in zip(*channels) for code in frame)
    body = b"WAVE" + chunk(b"fmt ", fmt) + chunk(b"data", data)
    if cues:
        points = b"".join(struct.pack("<II4sIII", key, 100 + i, b"data", 0, 0, t)
                          for i, (key, t) in enumerate(cues))
        body += chunk(b"cue ", struct.pack("<I", len(cues)) + points)
    return chunk(b"RIFF", body)


def cue_bytes(cues, start, stop):
    points = sorted((t - start, key) for key, t in cues if start <= t <= stop)
    if not points:
        return b""
    entries = b"".join(struct.pack("<II4sIII", key, t, b"data", 0, 0, t) for t, key in points)
    return chunk(b"cue ", struct.pack("<I", len(points)) + entries)


class FloatAudioTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="sweepglass double audio ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def run_cli(self, source, *args):
        cmd = [BINARY, source, "--force", "--quiet", *args]
        result = subprocess.run(list(map(str, cmd)), cwd=self.root, capture_output=True, timeout=20)
        self.assertEqual(result.returncode, 0, f"{result.args!r}\n{result.stderr!r}")

    def check(self, data, samples, *opts, floating=False, start=0, end=None, cues=()):
        end = len(samples) if end is None else end
        selected = samples[start:end]
        count = end - start
        source = self.root / "original.wav"
        source.write_bytes(data)
        first = self.root / "float.wav"
        simultaneous = self.root / "both.wav"
        pcm = self.root / "pcm.wav"
        second = self.root / "repeated.wav"
        allow = ("--allow-float",) if floating else ()
        copy = ("--copy-cues",) if cues else ()
        crop = ("--start-sample", start, "--end-sample", end, *opts, *allow, *copy)
        self.run_cli(source, *crop, "--float-audio", first)
        self.run_cli(source, *crop, "--audio", pcm)
        clean, quantized = first.read_bytes(), pcm.read_bytes()
        self.run_cli(source, *crop, *GRID, "--float-audio", simultaneous, "--audio", "both-pcm.wav",
                     "--features", "orig.csv", "--psd", "orig-psd.csv", "--channel-stats", "meters.csv")
        self.assertEqual(source.read_bytes(), data)
        self.assertEqual(clean, simultaneous.read_bytes())
        self.assertEqual(quantized, (self.root / "both-pcm.wav").read_bytes())

        footer = cue_bytes(cues, start, end)
        header = struct.pack("<4sI4s4sIHHIIHHH4sII4sI", b"RIFF", 50 + count * 8 + len(footer),
                             b"WAVE", b"fmt ", 18, 3, 1, RATE, RATE * 8, 8, 64, 0,
                             b"fact", 4, count, b"data", count * 8)
        self.assertEqual(len(header), 58)
        self.assertEqual(clean[:58], header)
        self.assertEqual(clean[58 + 8 * count:], footer)
        # Byte comparisons distinguish both signs of zero and adjacent doubles.
        self.assertEqual(clean[58:58 + 8 * count], struct.pack(f"<{count}d", *selected))
        self.assertEqual(quantized[44:], struct.pack(f"<{count}i", *map(pcm32, selected)) + footer)

        self.run_cli(first, "--allow-float", "--channel", 1, *GRID, *copy,
                     "--float-audio", second, "--audio", "round-pcm.wav",
                     "--features", "round.csv", "--psd", "round-psd.csv")
        self.assertEqual(second.read_bytes(), clean)
        self.assertEqual((self.root / "round-pcm.wav").read_bytes(), quantized)
        for suffix in (".csv", "-psd.csv"):
            before = rows((self.root / ("orig" + suffix)).read_bytes())
            after = rows((self.root / ("round" + suffix)).read_bytes())
            self.assertTrue(before)
            self.assertEqual(len(before), len(after))
            for a, b in zip(before, after):
                if "start_sample" in a:
                    self.assertEqual(int(a.pop("start_sample")) - start, int(b.pop("start_sample")))
                time = "time_s" if "time_s" in a else "max_time_s"
                self.assertAlmostEqual(float(a.pop(time)) - start / RATE, float(b.pop(time)), delta=1e-13)
                self.assertEqual(a, b)
        return clean

    def test_exact_channel_signed_zero_rails_and_subnormal_values(self):
        for bits in (32, 64):
            with self.subTest(bits=bits):
                smallest = 2.0 ** (-149 if bits == 32 else -1074)
                x = [.1, 0., -0., -1., 1., smallest, -smallest, math.nextafter(.5, 1.),
                     2**-32, -2**-32, 3 * 2**-32, -.01234567890123]
                source, stored = ieee([[.25] * len(x), x], bits, 3, rf64=bits == 64)
                data = self.check(source, [r[1] for r in stored], "--channel", 2,
                                  start=1, floating=True)
                self.assertEqual(data[58:74], struct.pack("<QQ", 0, 1 << 63))

    def test_integer_depths_and_unframed_tail(self):
        rng = random.Random(9421)
        for bits in (8, 16, 24, 32):
            with self.subTest(bits=bits):
                scale = 1 << (bits - 1)
                x = [rng.randrange(-scale, scale) for _ in range(8387 if bits == 24 else 179)]
                x[-5:] = [scale - 1, -scale, -1, 0, 1]
                source = integer_source([x], bits)
                self.check(source, [v / scale for v in x], start=12, end=len(x) - 2)

    def test_pcm32_mid_side_half_steps_and_saturation(self):
        high, low = (1 << 31) - 1, -(1 << 31)
        pairs = [(high, low), (low, high), (3, 0), (-3, 0), (1, 0), (0, 1)] * 11
        source = integer_source(list(zip(*pairs)), 32)
        for mode, sign in (("mid", 1), ("side", -1)):
            with self.subTest(mode=mode):
                values = [(a + sign * b) / 2**32 for a, b in pairs]
                self.check(source, values, "--channel", mode)

    def test_speaker_pair_and_six_channel_average(self):
        rng = random.Random(392)
        channels = [[rng.randrange(-2**22, 2**22) / 2**22 for _ in range(132)] for _ in range(6)]
        source, stored = ieee(channels, 64, 0x60f)
        for args, values in (
            (("--channel", "SL"), [r[4] for r in stored]),
            (("--channel", "mix"), [math.fsum(r) / 6 for r in stored]),
            (("--channel", "side", "--pair", "SR,FC"), [(r[5] - r[2]) / 2 for r in stored]),
            (("--channel", "mid", "--pair", "4,1"), [(r[3] + r[0]) / 2 for r in stored]),
        ):
            with self.subTest(mode=args):
                self.check(source, values, *args, start=7, end=119, floating=True)

    def test_sub_pcm32_tone_and_complete_cue_boundaries(self):
        x = [0., 2**-36, 0., -2**-36] * 34
        source, _ = ieee([[.5 + s for s in x], [.5 - s for s in x]], 64)
        self.check(source, x, "--channel", "side", floating=True)
        cues = [(19, 112), (4, 113), (2, 5), (8, 31), (5, 4), (0, 5), (7, 112)]
        samples = [i * 307 - 26000 for i in range(140)]
        pcm = integer_source([samples], 16, cues)
        self.check(pcm, [s / 32768 for s in samples], start=5, end=112, cues=cues)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
