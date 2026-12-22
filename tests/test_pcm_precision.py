"""Black-box tests for left-aligned integer PCM in extensible RIFF and RF64."""

import json
import math
from pathlib import Path
import random
import struct
import subprocess
import sys
import tempfile
import unittest

if __package__:
    from .test_cli import PCM_GUID, chunk, fmt, pcm, read_csv, wav
else:
    from test_cli import PCM_GUID, chunk, fmt, pcm, read_csv, wav


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
RATE = 8192


def encode(values, bits, valid):
    """Store signed valid-bit integers. Only 8-bit containers use offset binary."""
    shift = bits - valid
    if bits == 8:
        return bytes((v + (1 << (valid - 1))) << shift for v in values)
    return b"".join((v << shift).to_bytes(bits // 8, "little", signed=True) for v in values)


def extensible(payload, bits, valid, channels=1, *, rf64=False, pad_counted=False):
    spec = fmt(bits, channels, RATE, tag=0xfffe,
               extra=struct.pack("<HHI", 22, valid, 0) + PCM_GUID)
    header = spec + chunk(b"JUNK", b"odd")
    if not rf64:
        return wav(header, chunk(b"data", payload))
    pad = b"\0" if len(payload) % 2 else b""
    body = header + b"data" + b"\xff" * 4 + payload + pad
    count = len(payload) // (channels * (bits // 8))
    declared = len(payload) + (len(pad) if pad_counted else 0)
    sizes = struct.pack("<QQQI", 4 + 36 + len(body), declared, count, 0)
    return b"RF64" + b"\xff" * 4 + b"WAVE" + chunk(b"ds64", sizes) + body


def standard_reference(values, valid, channels):
    """Represent the same real samples as conventional full-width PCM32."""
    integers = (v * (1 << (32 - valid)) for v in values)
    return wav(fmt(32, channels, RATE), pcm(integers, 32))


def direct_bins(integers, valid):
    n = len(integers)
    scale = 1 << (valid - 1)
    values = [v / scale * math.sin(math.pi * i / n)**2 for i, v in enumerate(integers)]
    for k in range(n // 2 + 1):
        angle = math.tau * k / n
        x = math.fsum(v * math.cos(i * angle) for i, v in enumerate(values))
        y = math.fsum(v * math.sin(i * angle) for i, v in enumerate(values))
        yield math.hypot(x, y) * (2 if k in (0, n // 2) else 4) / n


class PrecisionTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="sweepglass precision ")
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.source = self.root / "input.wav"

    def invoke(self, *args, code=0):
        command = [BINARY, self.source, *args]
        result = subprocess.run(list(map(str, command)), cwd=self.root, timeout=20,
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, code, f"{result.args!r}\n{result.stderr}")
        if code:
            self.assertTrue(result.stderr.strip())
        return result.stdout

    def inspect(self, bits, valid, samples, channels=1, kind="RIFF"):
        info = json.loads(self.invoke("--inspect"))["input"]
        self.assertEqual(info["container"], kind)
        self.assertEqual(info["bits_per_sample"], bits)
        self.assertEqual(info["valid_bits_per_sample"], valid)
        self.assertEqual(info["samples_per_channel"], samples)
        self.assertEqual(info["channels"], channels)

    def tables(self, channel="mix", stereo=False):
        names = ["features", "spectrum", "peaks", "psd"]
        if stereo:
            names.append("stereo")
        with tempfile.TemporaryDirectory(dir=self.root) as folder:
            outputs = {name: Path(folder) / (name + ".csv") for name in names}
            args = [arg for name, path in outputs.items() for arg in ("--" + name, path)]
            self.invoke("--fft", 32, "--hop", 11, "--channel", channel, *args)
            return {name: path.read_bytes() for name, path in outputs.items()}

    def test_every_valid_width_against_direct_dft(self):
        rng = random.Random(391)
        features = self.root / "features.csv"
        bins = self.root / "bins.csv"
        for bits in (8, 16, 24, 32):
            for valid in range(1, bits + 1):
                with self.subTest(bits=bits, valid=valid):
                    scale = 1 << (valid - 1)
                    values = [rng.randrange(-scale, scale) for _ in range(16)]
                    values[6:10] = [0, -1, -scale, scale - 1]
                    raw = encode(values, bits, valid)
                    self.source.write_bytes(extensible(raw, bits, valid))
                    self.inspect(bits, valid, len(values))
                    self.invoke("--fft", 16, "--spectrum", bins, "--features", features, "--force")
                    feature, = read_csv(features)[1]
                    self.assertEqual(float(feature["peak"]), 1.0)
                    rms = math.sqrt(sum(v * v for v in values) / 16) / scale
                    self.assertAlmostEqual(float(feature["rms"]), rms, delta=1e-12)
                    actual = read_csv(bins)[1]
                    self.assertEqual(len(actual), 9)
                    for k, amplitude in enumerate(direct_bins(values, valid)):
                        self.assertEqual(int(actual[k]["bin"]), k)
                        self.assertAlmostEqual(float(actual[k]["amplitude"]), amplitude, delta=1e-12)

    def test_one_bit_unsigned_and_signed_extremes(self):
        # The smallest signed precision has two levels: -1 and 0.
        self.assertEqual(encode([-1, 0], 8, 1), b"\x00\x80")
        self.assertEqual(encode([-1, 0], 16, 1), b"\x00\x80\x00\x00")
        values = [-1, 0] * 37
        self.source.write_bytes(standard_reference(values, 1, 1))
        expected = self.tables()
        for bits in (8, 16, 24, 32):
            with self.subTest(bits=bits):
                self.source.write_bytes(extensible(encode(values, bits, 1), bits, 1))
                self.assertEqual(self.tables(), expected)

    def test_stereo_channel_views_match_full_width_pcm(self):
        rng = random.Random(181)
        for bits, valid, wide in [(8, 5, False), (16, 11, True), (24, 20, False),
                                  (24, 20, True), (32, 24, True), (32, 31, False)]:
            scale = 1 << (valid - 1)
            values = [rng.randrange(-scale, scale) for _ in range(76 * 2)]
            values[:6] = [-scale, scale - 1, 0, -1, 1, -scale]
            original = standard_reference(values, valid, 2)
            target = extensible(encode(values, bits, valid), bits, valid, 2, rf64=wide)
            self.source.write_bytes(target)
            self.inspect(bits, valid, 76, 2, "RF64" if wide else "RIFF")
            for view in ("mix", "side", 1, 2):
                with self.subTest(bits=bits, valid=valid, rf64=wide, channel=view):
                    self.source.write_bytes(original)
                    expected = self.tables(view, stereo=True)
                    self.source.write_bytes(target)
                    self.assertEqual(self.tables(view, stereo=True), expected)

    def test_odd_rf64_data_padding_is_not_sample_padding(self):
        for bits, valid in ((8, 3), (24, 20)):
            values = [-1, 0, 1, -(1 << (valid - 1))] * 16 + [1]
            raw = encode(values, bits, valid)
            self.assertEqual(len(raw) % 2, 1)
            self.source.write_bytes(standard_reference(values, valid, 1))
            expected = self.tables()
            for counted in (False, True):
                with self.subTest(bits=bits, counted=counted):
                    self.source.write_bytes(extensible(raw, bits, valid, rf64=True,
                                                       pad_counted=counted))
                    self.inspect(bits, valid, 65, kind="RF64")
                    self.assertEqual(self.tables(), expected)

    def test_seek_and_overlap_cross_nonintegral_decoder_batches(self):
        # 10,922 six-byte stereo frames fit in 64 KiB. The initial window
        # and each new hop both need multiple batches after a nonzero seek.
        size, hop, start = 16384, 10923, 11031
        count = start + size + 2 * hop + 17
        scale = 1 << 19
        left = [(i * 6581) % (2 * scale) - scale for i in range(count)]
        right = [(i * 31013 + 35) % (2 * scale) - scale for i in range(count)]
        raw = encode((v for pair in zip(left, right) for v in pair), 24, 20)
        self.source.write_bytes(extensible(raw, 24, 20, 2, rf64=True))
        target = self.root / "features.csv"
        args = ("--fft", size, "--hop", hop, "--start-sample", start,
                "--channel", 2, "--features", target)
        self.invoke(*args)
        rows = read_csv(target)[1]
        self.assertEqual(len(rows), 3)
        for j, row in enumerate(rows):
            pos = start + j * hop
            self.assertEqual(int(row["start_sample"]), pos)
            rms = math.sqrt(sum(v * v for v in right[pos:pos + size]) / size) / scale
            self.assertAlmostEqual(float(row["rms"]), rms, delta=1e-12)

        # Fail after the first output row, in the unselected channel of
        # the second read batch of the first hop. Keep the previous result.
        before = target.read_bytes()
        damaged = bytearray(raw)
        damaged[6 * (start + size + 10922)] |= 1
        self.source.write_bytes(extensible(damaged, 24, 20, 2, rf64=True))
        self.inspect(24, 20, count, 2, "RF64")
        self.invoke(*args, "--force", "--spectrum", "new.csv", code=1)
        self.assertEqual(target.read_bytes(), before)
        self.assertEqual(set(self.root.iterdir()), {self.source, target})

    def test_reject_nonzero_padding_including_unselected_channels(self):
        keep = self.root / "previous.csv"
        keep.write_bytes(b"preserved\n")
        for bits, valid in [(8, 1), (8, 7), (16, 5), (24, 20), (32, 1), (32, 24), (32, 31)]:
            # Exercise both ends of the padding region, including padding
            # covering multiple bytes. Corrupt the last channel only.
            for bit in sorted({0, bits - valid - 1}):
                for channels in (1, 2, 3):
                    with self.subTest(bits=bits, valid=valid, bit=bit, channels=channels):
                        raw = bytearray(encode([0] * (channels * 96), bits, valid))
                        index = (channels * 57 + channels - 1) * (bits // 8)
                        raw[index + bit // 8] |= 1 << (bit % 8)
                        self.source.write_bytes(extensible(raw, bits, valid, channels))
                        self.inspect(bits, valid, 96, channels)
                        self.invoke("--fft", 32, "--hop", 32, "--channel", 1, "--force",
                                    "--features", keep, "--psd", "new.csv", code=1)
                        self.assertEqual(keep.read_bytes(), b"preserved\n")
                        self.assertEqual(set(self.root.iterdir()), {self.source, keep})

    def test_invalid_declared_width_and_ordinary_pcm_metadata(self):
        for bits in (8, 16, 24, 32):
            self.source.write_bytes(wav(fmt(bits, 1, RATE), pcm([0] * 32, bits)))
            self.inspect(bits, bits, 32)
            for declared in (0, bits + 1):
                with self.subTest(bits=bits, valid=declared):
                    raw = encode([0] * 32, bits, bits)
                    self.source.write_bytes(extensible(raw, bits, declared))
                    self.invoke("--inspect", code=1)
                    self.invoke("--features", "invalid.csv", code=1)
                    self.assertFalse((self.root / "invalid.csv").exists())


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
