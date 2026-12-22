"""Independent IEEE WAV fixtures, direct Hann projection and PCM32 conversions."""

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
RATE = 11003
LOW, HIGH = -(1 << 31), (1 << 31) - 1
GUID = bytes.fromhex("03000000 0000 1000 8000 00aa00389b71")
GRID = ("--fft", 64, "--window", 32, "--hop", 11, "--floor-db", -234)


def chunk(tag, data):
    return tag + struct.pack("<I", len(data)) + data + bytes(len(data) % 2)


def ieee(channels, bits, mask=None, rf64=False):
    """Return the WAV and exact Python representations of its stored samples."""
    count, size = len(channels), len(channels[0])
    stride = count * (bits // 8)
    tag = 3 if mask is None else 0xfffe
    fmt = struct.pack("<HHIIHH", tag, count, RATE, RATE * stride, stride, bits)
    fmt += b"\0\0" if mask is None else struct.pack("<HHI", 22, bits, mask) + GUID
    frame = struct.Struct("<" + {32: "f", 64: "d"}[bits] * count)
    pcm = b"".join(frame.pack(*values) for values in zip(*channels))
    head = chunk(b"fmt ", fmt) + chunk(b"fact", struct.pack("<I", size)) + chunk(b"JUNK", b"odd")
    if rf64:
        body = head + b"data\xff\xff\xff\xff" + pcm
        ds = struct.pack("<QQQI", 40 + len(body), len(pcm), size, 0)
        raw = b"RF64\xff\xff\xff\xffWAVE" + chunk(b"ds64", ds) + body
    else:
        raw = chunk(b"RIFF", b"WAVE" + head + chunk(b"data", pcm))
    return raw, list(frame.iter_unpack(pcm))


def pcm32(x):
    numerator, denominator = x.as_integer_ratio()
    magnitude, rest = divmod(abs(numerator) << 31, denominator)
    magnitude += int(2 * rest >= denominator)
    return max(LOW, min(HIGH, -magnitude if x < 0 else magnitude))


def rows(data):
    return list(csv.DictReader(io.StringIO(data.decode("ascii"))))


def direct(values):
    # The remaining samples of the 32-point window and the 64-point grid are zero.
    weighted = [v * math.sin(math.pi * j / 32)**2 for j, v in enumerate(values)]
    for k in range(33):
        a = math.tau * k / 64
        real = math.fsum(x * math.cos(a * j) for j, x in enumerate(weighted))
        imag = math.fsum(x * math.sin(a * j) for j, x in enumerate(weighted))
        yield math.hypot(real, imag) / (16 if k in (0, 32) else 8)


class FloatTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="sweepglass IEEE ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def export(self, data, names, *opts, allow=True):
        source = self.root / "source.wav"
        source.write_bytes(data)
        with tempfile.TemporaryDirectory(dir=self.root) as tmp:
            targets = {name: Path(tmp) / name for name in names}
            args = [a for k, path in targets.items() for a in ("--" + k, path)]
            cmd = [BINARY, source, "--quiet", *GRID, *opts, *args]
            if allow:
                cmd.append("--allow-float")
            result = subprocess.run(list(map(str, cmd)), cwd=self.root, timeout=20, capture_output=True)
            self.assertEqual(result.returncode, 0, f"{result.args!r}\n{result.stderr!r}")
            return {name: path.read_bytes() for name, path in targets.items()}

    def check(self, data, values, *opts, start=0, end=None):
        end = len(values) if end is None else end
        x = values[start:end]
        outputs = self.export(data, ("spectrum", "features", "audio", "band-audio", "peaks"),
                              "--start-sample", start, "--end-sample", end, *opts)
        self.assertEqual(outputs["audio"], outputs["band-audio"])
        with wave.open(io.BytesIO(outputs["audio"]), "rb") as file:
            self.assertEqual(file.getparams()[:4], (1, 4, RATE, len(x)))
            codes = struct.unpack(f"<{len(x)}i", file.readframes(len(x)))
        self.assertEqual(codes, tuple(map(pcm32, x)))
        spectrum = rows(outputs["spectrum"])
        features = rows(outputs["features"])
        starts = range(0, max(1, len(x) - 31), 11)
        self.assertEqual(len(spectrum), 33 * len(starts))
        self.assertEqual(len(features), len(starts))
        for i, offset in enumerate(starts):
            frame = x[offset:offset + 32]
            scale = max(map(abs, frame))
            tolerance = scale * 3e-13
            self.assertEqual(int(features[i]["valid_samples"]), len(frame))
            expected = math.sqrt(math.fsum(v * v for v in frame) / len(frame))
            self.assertAlmostEqual(float(features[i]["rms"]), expected, delta=tolerance)
            for k, amplitude in enumerate(direct(frame)):
                row = spectrum[33 * i + k]
                self.assertEqual((int(row["frame"]), int(row["start_sample"]), int(row["bin"])),
                                 (i, start + offset, k))
                self.assertAlmostEqual(float(row["amplitude"]), amplitude, delta=tolerance,
                                       msg=(i, k, amplitude))
        return outputs

    def test_fractional_chirp_after_storage_rounding(self):
        x = [.013 + .84 * math.cos(.13 + math.tau * (913.2 * t + 35100 * t * t))
             for t in (i / RATE for i in range(153))]
        for bits, mask, rf64 in ((32, None, False), (64, None, True),
                                 (32, 4, True), (64, 4, False)):
            with self.subTest(bits=bits, mask=mask, rf64=rf64):
                data, decoded = ieee([x], bits, mask, rf64)
                stored = [v for v, in decoded]
                self.assertEqual(stored == x, bits == 64)
                self.check(data, stored, start=13, end=144)
                self.check(data, stored, start=25, end=36)

    def test_exact_pcm_lattice_matches_integer_exports(self):
        rng = random.Random(5214)
        integer = [[rng.randint(-32768, 32767) for _ in range(168)] for _ in range(2)]
        raw = b"".join(struct.pack("<hh", a, b) for a, b in zip(*integer))
        fmt = struct.pack("<HHIIHH", 1, 2, RATE, RATE * 4, 4, 16)
        pcm = chunk(b"RIFF", b"WAVE" + chunk(b"fmt ", fmt) + chunk(b"data", raw))
        values = [[s / 32768 for s in channel] for channel in integer]
        names = ("spectrum", "features", "peaks", "psd", "audio", "band-audio", "envelope",
                 "stereo", "delay", "coherence", "aligned-audio")
        options = ("--channel", "side", "--pair", "2,1", "--min-hz", 370, "--max-hz", 3120,
                   "--phase", "--reassign", "--lag-samples", -5)
        expected = self.export(pcm, names, *options, allow=False)
        for bits, mask in ((32, None), (64, 3)):
            data, _ = ieee(values, bits, mask)
            actual = self.export(data, names, *options)
            for name in names:
                self.assertEqual(expected[name], actual[name], (bits, name))

    def test_multichannel_mix_named_signal_and_ordered_pair(self):
        rng = random.Random(419)
        channels = [[rng.uniform(-.97, .97) for _ in range(79)] for _ in range(6)]
        for bits in (32, 64):
            data, decoded = ieee(channels, bits, mask=0x60f, rf64=True)
            for mode, values, options in (
                ("mix", [math.fsum(r) / 6 for r in decoded], ()),
                (2, [r[1] for r in decoded], ()),
                ("SL", [r[4] for r in decoded], ()),
                ("side", [(r[5] - r[2]) / 2 for r in decoded], ("--pair", "SR,FC")),
                ("mid", [(r[1] + r[4]) / 2 for r in decoded], ("--pair", "2,5")),
            ):
                with self.subTest(bits=bits, mode=mode):
                    self.check(data, values, "--channel", mode, *options, start=3, end=76)

    def test_full_scale_rails_and_half_code_rounding(self):
        x = [-1., 1., 1., 0., -0., 2**-32, -2**-32, 3 * 2**-32, -3 * 2**-32,
             1 - 2**-31, -1 + 2**-31, 1 - 2**-24, -1 + 2**-24, .125]
        for bits in (32, 64):
            with self.subTest(bits=bits):
                data, decoded = ieee([x], bits)
                stored = [s for s, in decoded]
                outputs = self.check(data, stored)
                self.assertEqual(struct.unpack_from("<9i", outputs["audio"], 44),
                                 (LOW, HIGH, HIGH, 0, 0, 1, -1, 2, -2))
                stats, = rows(self.export(data, ("channel-stats",))["channel-stats"])
                self.assertEqual(int(stats["positive_rail_samples"]), stored.count(1.))
                self.assertEqual(int(stats["negative_rail_samples"]), stored.count(-1.))
                self.assertEqual(int(stats["zero_samples"]), 2)
                self.assertEqual(int(stats["longest_rail_run"]), 2)
                self.assertEqual(int(stats["peak_sample"]), 0)

    def test_sub_pcm32_peak_survives_until_export(self):
        level = 2**-36
        tiny = [0., level, 0., -level] * 19
        for bits, channels, mode in (
            (32, [tiny], "mix"),
            (64, [[.5 + s for s in tiny], [.5 - s for s in tiny]], "side"),
            (64, [[.5 + s for s in tiny], [-.5 + s for s in tiny]], "mix"),
        ):
            with self.subTest(bits=bits, mode=mode):
                data, _ = ieee(channels, bits)
                outputs = self.check(data, tiny, "--channel", mode)
                self.assertEqual(outputs["audio"][44:], bytes(4 * len(tiny)))
                first = rows(outputs["peaks"])[0]
                self.assertEqual(int(first["bin"]), 16)
                self.assertAlmostEqual(float(first["amplitude"]), level, delta=level * 1e-12)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
