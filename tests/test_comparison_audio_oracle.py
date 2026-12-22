"""Check comparative IEEE64 WAVs against exact selections, lags and difference energy."""

import math
from pathlib import Path
import random
import struct
import subprocess
import sys
import tempfile
import unittest

if __package__:
    from .test_float_audio_oracle import integer_source
    from .test_float_oracle import RATE, ieee, rows
else:
    from test_float_audio_oracle import integer_source
    from test_float_oracle import RATE, ieee, rows


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"


def rms(x):
    return math.sqrt(math.fsum(v * v for v in x) / len(x))


class ComparisonAudioTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="sweepglass pair renders ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def run_cli(self, source, *args):
        cmd = [BINARY, source, "--quiet", "--force", *args]
        proc = subprocess.run(list(map(str, cmd)), cwd=self.root, capture_output=True, timeout=20)
        self.assertEqual(proc.returncode, 0, f"{proc.args!r}\n{proc.stderr!r}")

    def payload(self, path, size, channels):
        stride = channels * 8
        data = path.read_bytes()
        self.assertEqual(len(data), 58 + size * stride)
        self.assertEqual(struct.unpack_from("<4sI4s4sIHHIIHHH4sII4sI", data),
                         (b"RIFF", len(data) - 8, b"WAVE", b"fmt ", 18, 3, channels, RATE,
                          RATE * stride, stride, 64, 0, b"fact", 4, size, b"data", size * stride))
        return data[58:]

    def check(self, source_bytes, ref_bytes, signal, reference, *, start, ref_start=None,
              mode=(), m=64, hop=23):
        count = len(signal)
        self.assertEqual(count, len(reference))
        source = self.root / "input.wav"
        other = self.root / "reference.wav"
        source.write_bytes(source_bytes)
        other.write_bytes(ref_bytes)
        options = ["--reference", other, "--start-sample", start,
                   "--end-sample", start + count, *mode]
        if ref_start is not None:
            options.extend(["--reference-start", ref_start])
        pair, delta = self.root / "pair.wav", self.root / "delta.wav"
        self.run_cli(source, *options, "--pair-audio", pair)
        self.run_cli(source, *options, "--difference-audio", delta)
        difference = [(x - r) * .5 for r, x in zip(reference, signal)]
        interleaved = [v for r, x in zip(reference, signal) for v in (r, x)]
        self.assertEqual(self.payload(pair, count, 2), struct.pack(f"<{2 * count}d", *interleaved))
        self.assertEqual(self.payload(delta, count, 1), struct.pack(f"<{count}d", *difference))

        grid = ("--fft", 2 * m, "--window", m, "--hop", hop)
        self.run_cli(source, *options, *grid, "--max-lag", 8,
                     "--pair-audio", "joint.wav", "--difference-audio", "joint delta.wav",
                     "--compare", "bins.csv", "--compare-frames", "frames.csv")
        self.assertEqual(pair.read_bytes(), (self.root / "joint.wav").read_bytes())
        self.assertEqual(delta.read_bytes(), (self.root / "joint delta.wav").read_bytes())
        self.assertEqual(source.read_bytes(), source_bytes)
        self.assertEqual(other.read_bytes(), ref_bytes)

        # The side channel uses (left - right)/2, the opposite sign to delta.
        side = self.root / "side.wav"
        self.run_cli(pair, "--allow-float", "--channel", "side", "--float-audio", side,
                     *grid, "--max-lag", 8, "--delay", "delays.csv")
        values = struct.unpack(f"<{count}d", self.payload(side, count, 1))
        self.assertEqual(values, tuple(-v for v in difference))
        self.run_cli(delta, "--allow-float", *grid, "--features", "features.csv", "--psd", "psd.csv")

        def read(name):
            return rows((self.root / name).read_bytes())

        frames, delays, features = read("frames.csv"), read("delays.csv"), read("features.csv")
        offsets = range(0, max(1, count - m + 1), hop)
        for values in (frames, delays, features):
            self.assertEqual(len(values), len(offsets))
        for offset, row, lag, feature in zip(offsets, frames, delays, features):
            self.assertEqual(row["lag_samples"], lag["lag_samples"])
            self.assertEqual(row["lag_correlation"], lag["correlation"])
            expected = rms(difference[offset:offset + m])
            self.assertTrue(math.isclose(float(feature["rms"]), expected, rel_tol=2e-13))
            self.assertTrue(math.isclose(float(row["difference_rms"]), 2 * expected, rel_tol=2e-13))
        bins, psd = read("bins.csv"), read("psd.csv")
        self.assertEqual(len(bins), m + 1)
        self.assertEqual(len(psd), len(bins))
        for row, power in zip(bins, psd):
            self.assertEqual(row["bin"], power["bin"])
            self.assertTrue(math.isclose(float(row["difference_psd_per_hz"]),
                                         4 * float(power["psd_per_hz"]), rel_tol=1e-11))
        return delays, difference

    def test_known_lags_order_polarity_and_energy(self):
        r = [0] * 64
        r[10], r[20], r[37], r[48] = 16000, -16000, -8000, 8000
        for lag, polarity in ((5, 1), (-4, -1)):
            with self.subTest(lag=lag):
                x = [polarity * r[i - lag] // 2 if 0 <= i - lag < 64 else 0 for i in range(64)]
                source = integer_source([[32767] * 11 + x + [-32768] * 13], 16)
                ref = integer_source([[v * 256 for v in r]], 24)
                delays, d = self.check(source, ref, [v / 32768 for v in x], [v / 32768 for v in r],
                                       start=11, ref_start=0)
                self.assertEqual(int(delays[0]["lag_samples"]), lag)
                self.assertEqual(float(delays[0]["correlation"]), polarity)
                self.assertAlmostEqual(rms(d), math.sqrt(1.25) * rms(r) / 65536, delta=1e-15)

    def test_default_offset_ragged_tail_and_partial_selections(self):
        rng = random.Random(4307)
        a = [rng.randrange(-128, 128) for _ in range(198)]
        b = [rng.randrange(-2**31, 2**31) for _ in range(227)]
        source, other = integer_source([a], 8), integer_source([b], 32)
        for length in (1, 3, 43, 64, 86, 137):
            with self.subTest(length=length):
                signal = [v / 128 for v in a[27:27 + length]]
                ref = [v / 2**31 for v in b[27:27 + length]]
                self.check(source, other, signal, ref, start=27)

    def test_primary_pair_and_distinct_external_speaker(self):
        rng = random.Random(1014)
        channels = [[rng.randrange(-2**23, 2**23) for _ in range(218)] for _ in range(4)]
        source = integer_source(channels, 24)
        reference, stored = ieee([[rng.uniform(-1, 1) for _ in range(293)] for _ in range(2)],
                                 32, mask=3, rf64=True)
        signal = [(channels[3][i] - channels[1][i]) / 2**24 for i in range(13, 172)]
        for mode, values in ((None, [(l + r) / 2 for l, r in stored]),
                             ("FR", [r for _, r in stored]), (1, [l for l, _ in stored]),
                             ("side", [(l - r) / 2 for l, r in stored])):
            with self.subTest(reference=mode):
                args = ["--channel", "side", "--pair", "4,2", "--allow-float"]
                if mode is not None:
                    args.extend(["--reference-channel", mode])
                self.check(source, reference, signal, values[81:240], start=13, ref_start=81, mode=args)

    def test_full_scale_and_sub_pcm_differences(self):
        r = [-1., 1., .25, -.25, .875, -.875, .5, -.5] * 29
        x = [1., -1.] + [v + (2**-43 if v < 0 else -2**-43) for v in r[2:]]
        source = ieee([[.125] * 9 + x], 64, rf64=True)[0]
        other = ieee([[.5] * 18 + r], 64)[0]
        _, d = self.check(source, other, x, r, start=9, ref_start=18,
                          mode=("--allow-float", "--channel", 1, "--reference-channel", 1))
        self.assertEqual(d[:2], [1., -1.])
        self.assertEqual(abs(d[-1]), 2**-44)

    def test_long_nondivisor_hop_keeps_every_sample_once(self):
        count = 65536 + 317
        x = [(i * 7297 + 37) % 65536 - 32768 for i in range(count)]
        r = [(i * 1259 + 123) % 65536 - 32768 for i in range(count)]
        source = integer_source([[31000] * 29 + x + [30000] * 11], 16)
        other = integer_source([[-31000] * 47 + r + [-30000] * 19], 16)
        self.check(source, other, [s / 32768 for s in x], [s / 32768 for s in r],
                   start=29, ref_start=47, m=512, hop=177)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
