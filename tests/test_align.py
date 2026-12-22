"""Check stereo alignment from signed PCM codes and measured delays."""

import csv
from fractions import Fraction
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
LOW, HIGH = -(1 << 31), (1 << 31) - 1


def chunk(name, payload):
    return name + struct.pack("<I", len(payload)) + payload + b"\0" * (len(payload) % 2)


def read_rows(path):
    with path.open(encoding="ascii", newline="") as file:
        return list(csv.DictReader(file))


class AlignTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="sweepglass align ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / "stereo source.wav"
        self.output = self.root / "aligned pair.wav"

    def write(self, left, right, bits=16, rate=44100, *, valid=None, rf64=False):
        self.assertEqual(len(left), len(right))
        self.left, self.right, self.rate = left, right, rate
        self.valid = bits if valid is None else valid
        stride = bits // 4
        tag = 1 if valid is None else 0xfffe
        fmt = struct.pack("<HHIIHH", tag, 2, rate, rate * stride, stride, bits)
        if valid is not None:
            fmt += struct.pack("<HHI", 22, valid, 3)
            fmt += bytes.fromhex("01000000 0000 1000 8000 00aa00389b71")
        bias = 128 if bits == 8 else 0
        raw = b"".join(((v << (bits - self.valid)) + bias).to_bytes(
            bits // 8, "little", signed=bits != 8) for pair in zip(left, right) for v in pair)
        # Deliberate metadata, a padded odd-sized ancillary chunk and an
        # optional RF64 input must never leak into an ordinary short export.
        head = chunk(b"fmt ", fmt) + chunk(b"JUNK", b"abc")
        tail = chunk(b"LIST", b"INFO" + chunk(b"INAM", b"field recording\0"))
        if rf64:
            body = head + b"data\xff\xff\xff\xff" + raw + tail
            sizes = struct.pack("<QQQI", 4 + 36 + len(body), len(raw), len(left), 0)
            data = b"RF64\xff\xff\xff\xffWAVE" + chunk(b"ds64", sizes) + body
        else:
            body = b"WAVE" + head + chunk(b"data", raw) + tail
            data = b"RIFF" + struct.pack("<I", len(body)) + body
        self.source.write_bytes(data)

    def invoke(self, *args, source=None):
        cmd = [BINARY, source or self.source, "--quiet", "--force", *args]
        proc = subprocess.run(list(map(str, cmd)), cwd=self.root, capture_output=True, timeout=30)
        self.assertEqual(proc.returncode, 0, f"{proc.args!r}\n{proc.stderr!r}")

    def check(self, lag=None, *, invert=False, first=0, end=None, seconds=None, extras=()):
        options = ["--aligned-audio", self.output, *extras]
        if lag is not None:
            options.extend(["--lag-samples", lag])
        else:
            lag = 0
        if invert:
            options.append("--invert-right")
        if seconds:
            first, end = [math.ceil(Fraction(t) * self.rate) for t in seconds]
            options.extend(["--start-s", seconds[0], "--end-s", seconds[1]])
        elif first or end is not None:
            options.extend(["--start-sample", first, "--end-sample", len(self.left) if end is None else end])
        self.invoke(*options)
        left, right = self.left[first:end], self.right[first:end]
        frames = len(left) - abs(lag)
        self.assertGreater(frames, 0)
        if lag > 0:
            right = right[lag:]
        elif lag < 0:
            left = left[-lag:]
        data = self.output.read_bytes()
        size = 8 * frames
        self.assertEqual(len(data), 44 + size)
        self.assertEqual(struct.unpack("<4sI4s4sIHHIIHH4sI", data[:44]),
                         (b"RIFF", 36 + size, b"WAVE", b"fmt ", 16, 1, 2,
                          self.rate, 8 * self.rate, 8, 32, b"data", size))
        with wave.open(io.BytesIO(data), "rb") as stream:
            self.assertEqual(stream.getparams()[:4], (2, 4, self.rate, frames))
            payload = stream.readframes(frames)
            self.assertEqual(stream.readframes(1), b"")
        self.assertEqual(len(payload), size)
        shift = 32 - self.valid
        for i, ((a, b), observed) in enumerate(zip(zip(left, right), struct.iter_unpack("<ii", payload))):
            expected = (a << shift, min(HIGH, (-b if invert else b) << shift))
            if expected != observed:
                self.fail(f"stereo sample {i}: observed {observed}, expected {expected}")
        return data

    def test_exact_depth_expansion_default_lag_and_sign(self):
        rng = random.Random(421)
        for bits, rate in ((8, 8000), (16, 44100), (24, 96000), (32, 192001)):
            with self.subTest(bits=bits):
                limit = 1 << (bits - 1)
                a, b = [[rng.randrange(-limit, limit) for _ in range(129)] for _ in range(2)]
                a[:6] = [-limit, limit - 1, 0, -1, 1, 2]
                b[:6] = [limit - 1, -limit, 1 - limit, 0, 1, -1]
                self.write(a, b, bits, rate)
                plain = self.check()
                self.assertEqual(self.check(0), plain)
                inverted = self.check(invert=True)
                self.assertEqual(struct.unpack_from("<ii", inverted, 44 + 8),
                                 ((limit - 1) << (32 - bits), HIGH))
                self.check(1, invert=True)
                self.check(-1)

    def test_left_aligned_precision_and_short_rf64_inputs(self):
        rng = random.Random(937)
        for bits, valid in ((8, 1), (8, 5), (16, 11), (24, 20), (32, 24), (32, 31)):
            with self.subTest(bits=bits, valid=valid):
                scale = 1 << (valid - 1)
                a, b = [[rng.randrange(-scale, scale) for _ in range(107)] for _ in range(2)]
                a[13], b[17] = scale - 1, -scale
                self.write(a, b, bits, valid=valid)
                reference = self.check(-7, invert=True, first=3, end=102)
                self.write(a, b, bits, valid=valid, rf64=True)
                self.assertEqual(self.check(-7, invert=True, first=3, end=102), reference)

    def test_fractional_selection_and_maximum_offsets_leave_one_pair(self):
        # At 8 kHz the exact start and end round up to 13 and 32782.
        a, b = [127] * 32800, [-128] * 32800
        a[13], b[13] = -109, -128
        a[32781], b[32781] = 79, -73
        self.write(a, b, 8, 8000)
        for lag in (32768, -32768):
            with self.subTest(lag=lag):
                result = self.check(lag, seconds=(".001500001", "4.097749999"), invert=True)
                self.assertEqual(len(result), 52)
                self.assertEqual(self.check(lag, first=13, end=32782, invert=True), result)
        self.assertEqual(len(self.check(first=13, end=14)), 52)

    def test_pcm32_extremes_and_highest_stereo_byte_rate(self):
        a = [LOW, HIGH, 0, 1, -1, LOW + 1, HIGH - 1]
        b = [LOW, LOW + 1, LOW + 2, HIGH, HIGH - 1, 0, -1]
        self.write(a, b, 32, ((1 << 32) - 1) // 8)
        result = self.check(invert=True)
        self.assertEqual([r for _, r in struct.iter_unpack("<ii", result[44:])],
                         [HIGH, HIGH, HIGH - 1, -HIGH, 1 - HIGH, 0, 1])

    def test_large_signed_offsets_cross_packed_decoder_batches(self):
        # Six-byte frames do not divide a 64 KiB read evenly.
        first, count = 11507, 86011
        end = first + count
        a = [((45971 * i + 103) % (1 << 24)) - (1 << 23) for i in range(end + 19)]
        b = [((5107 * i + 439) % (1 << 24)) - (1 << 23) for i in range(end + 19)]
        for offset in (0, 10921, 10922, 32767, 32768, 65536, count - 1):
            a[first + offset], b[first + offset] = 8388607, -8388608
        self.write(a, b, 24, 48000)
        extras = ("--channel", "side", "--window", 16384, "--fft", 16384, "--hop", 10923,
                  "--delay", "long.csv", "--peaks", "peaks.csv", "--top", 2,
                  "--envelope", "meter.csv", "--columns", 13)
        for lag in (-32768, -10923, 10923, 32768):
            with self.subTest(lag=lag):
                self.check(lag, first=first, end=end, invert=lag < 0, extras=extras)

    def test_frame_outputs_unchanged_and_ignored_tail_exported(self):
        # Three complete windows cover the first 54 of 64 selected samples.
        # All actual audio lies in the final ten, beyond the analysis grid.
        a = [32767] * 7 + [0] * 54 + [-3000, 5500] * 5 + [-32768] * 41
        b = [-32768] * 7 + [0] * 54 + [1000, -7300] * 5 + [32767] * 41
        self.write(a, b, rate=8000)
        options = ("--window", 32, "--fft", 128, "--hop", 11, "--channel", "side",
                   "--min-hz", 500, "--max-hz", 2500, "--max-lag", 13, "--phase")
        names = ("delay", "spectrum", "peaks", "features", "channel-stats", "audio", "stereo")
        flags = [x for name in names for x in ("--" + name, name + ".out")]
        self.invoke("--start-sample", 7, "--end-sample", 71, *options, *flags)
        original = {name: (self.root / (name + ".out")).read_bytes() for name in names}
        frames = read_rows(self.root / "delay.out")
        self.assertEqual(len(frames), 3)
        self.assertTrue(all(row["lag_samples"] == "" for row in frames))
        for lag in (-5, 5):
            with self.subTest(lag=lag):
                plain = self.check(lag, invert=True, first=7, end=71)
                pair = self.check(lag, invert=True, first=7, end=71, extras=(*options, *flags))
                self.assertEqual(plain, pair)
                self.assertTrue(all(struct.unpack_from("<ii", pair, len(pair) - 8)))
                for name in names:
                    self.assertEqual((self.root / (name + ".out")).read_bytes(), original[name], name)

    def test_align_using_measured_lag_and_polarity_then_remeasure(self):
        rng = random.Random(214)
        base = [rng.randrange(-24000, 24000) for _ in range(52)]
        packet = base + [-v for v in base]
        rng.shuffle(packet)
        delay = self.root / "delay.csv"
        measure = ("--delay", delay, "--fft", 512, "--window", 256, "--hop", 256, "--max-lag", 32)
        for shift, sign in ((23, 1), (-19, -1), (7, -1), (-31, 1)):
            with self.subTest(shift=shift, sign=sign):
                a, b = [0] * 256, [0] * 256
                a[61:61 + len(packet)] = packet
                b[61 + shift:61 + shift + len(packet)] = [sign * x for x in packet]
                self.write(a, b)
                self.invoke(*measure)
                before, = read_rows(delay)
                measured = int(before["lag_samples"])
                invert = float(before["correlation"]) < 0
                self.assertEqual((measured, invert), (shift, sign < 0))
                aligned = self.check(measured, invert=invert)
                self.assertTrue(all(l == r for l, r in struct.iter_unpack("<ii", aligned[44:])))
                copy = self.root / "second pass.wav"
                self.invoke(*measure, "--aligned-audio", copy, source=self.output)
                after, = read_rows(delay)
                self.assertEqual(int(after["valid_samples"]), 256 - abs(shift))
                self.assertEqual(int(after["lag_samples"]), 0)
                self.assertAlmostEqual(float(after["correlation"]), 1, delta=1e-12)
                self.assertEqual(copy.read_bytes(), aligned)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
