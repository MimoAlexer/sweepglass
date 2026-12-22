"""Verify external noise learning against physical mono and same-file controls."""

import csv
import io
from pathlib import Path
import random
import struct
import subprocess
import sys
import tempfile
import unittest


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
RATE = 11003
GRID = ("--window", 32, "--fft", 64, "--hop", 13)
MAIN = ("--start-sample", 113, "--end-sample", 239)
BAND = ("--min-hz", 301, "--max-hz", 4260)
FILTER = ("--noise-factor", .83, "--reduction-db", 12.5)
STEREO = ("stereo", "delay", "coherence", "aligned-audio")
PRIMARY = ("noise-profile", "band-audio", "audio", "features")
SPEAKERS = ("FL", "FR", "FC", "LFE", "SL", "SR")


def chunk(tag, data):
    return tag + struct.pack("<I", len(data)) + data + bytes(len(data) % 2)


def signals(seed, count, size, valid):
    """PCM32 codes chosen so every channel average is also exactly representable."""
    rng = random.Random(seed)
    limit = (1 << (valid - 1)) // count
    step = count << (32 - valid)
    return [[step * rng.randrange(-limit, limit) for _ in range(size)] for _ in range(count)]


def recording(channels, bits=32, valid=32, mask=0, rf64=False):
    count = len(channels)
    stride = count * (bits // 8)
    ext = bool(mask) or bits != valid
    fmt = struct.pack("<HHIIHH", 0xfffe if ext else 1, count, RATE, RATE * stride, stride, bits)
    if ext:
        fmt += struct.pack("<HHI", 22, valid, mask)
        fmt += bytes.fromhex("01000000 0000 1000 8000 00aa00389b71")
    pcm = b"".join(((code >> (32 - bits)) + (128 if bits == 8 else 0))
                   .to_bytes(bits // 8, "little", signed=bits != 8)
                   for frame in zip(*channels) for code in frame)
    head = chunk(b"fmt ", fmt) + chunk(b"JUNK", b"abc")
    if rf64:
        body = head + b"data\xff\xff\xff\xff" + pcm + bytes(len(pcm) % 2)
        ds64 = struct.pack("<QQQI", 40 + len(body), len(pcm), len(channels[0]), 0)
        return b"RF64\xff\xff\xff\xffWAVE" + chunk(b"ds64", ds64) + body
    return chunk(b"RIFF", b"WAVE" + head + chunk(b"data", pcm))


def mono(channels, mode):
    if mode is None or mode in ("mix", "mid"):
        return [sum(pair) // len(pair) for pair in zip(*channels)]
    if mode == "side":
        return [(l - r) // 2 for l, r in zip(*channels)]
    if isinstance(mode, int):
        return channels[mode - 1]
    return channels[SPEAKERS.index(mode.upper())]


class NoiseFileTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="sweepglass external noise ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def save(self, name, payload):
        path = self.root / name
        path.write_bytes(payload)
        return path

    def render(self, source, outputs, *options):
        with tempfile.TemporaryDirectory(dir=self.root) as folder:
            files = {key: Path(folder) / key for key in outputs}
            flags = [v for key, path in files.items() for v in ("--" + key, path)]
            cmd = [BINARY, source, "--quiet", *GRID, *MAIN, *options, *flags]
            proc = subprocess.run(list(map(str, cmd)), cwd=self.root, timeout=20, capture_output=True)
            self.assertEqual(proc.returncode, 0, f"{proc.args!r}\n{proc.stderr!r}")
            return {k: p.read_bytes() for k, p in files.items()}

    def check(self, channels, bits, valid, mode=None, bounds=None, *, mask=0, rf64=False,
              pair=(6, 3), target_mode="side", band=BAND):
        # Main selection begins after the shorter references. Longer references
        # use a range extending beyond the original target recording's EOF.
        source = signals(4972, 6, 257, 20)
        target = self.save("target.wav", recording(source, 24, 20, 0x60f))
        selected = [source[k - 1] for k in pair]
        dry = mono(selected if target_mode in ("side", "mid") else source, target_mode)
        stereo = self.save("independent pair.wav", recording(selected))
        reference = recording(channels, bits, valid, mask, rf64)
        external = self.save("outside reference.wav", reference)
        noise = mono(channels, mode)
        options = ["--noise-file", external]
        if mode is not None:
            options += ["--noise-channel", mode]
        if bounds is not None:
            first, end = bounds
            options += ["--noise-range", f"{first}:{end}"]
            noise = noise[first:end]
        isolated = self.save("cropped reference.wav", recording([noise]))
        begin = len(dry) + 7
        joined = self.save("single file.wav", recording([dry + [1234567] * 7 + noise + [895] * 17]))
        legacy = ("--noise-range", f"{begin}:{begin + len(noise)}")
        common = (*band, "--band-gain-db", -2.25, *FILTER)
        expected = self.render(joined, PRIMARY, *legacy, *common)
        physical = self.render(target, PRIMARY + STEREO, *common, "--noise-file", isolated,
                               "--channel", target_mode, "--pair", f"{pair[0]},{pair[1]}")
        actual = self.render(target, PRIMARY + STEREO, *common, *options, "--channel", target_mode,
                             "--pair", f"{SPEAKERS[pair[0] - 1]},{SPEAKERS[pair[1] - 1]}")
        for key in PRIMARY:
            self.assertEqual(physical[key], expected[key], key)
            self.assertEqual(actual[key], expected[key], key)
        paired = self.render(stereo, STEREO, *band)
        for key in STEREO:
            self.assertEqual(actual[key], paired[key], key)
            self.assertEqual(physical[key], paired[key], key)

        # With no --noise-channel, even a target speaker absent from the
        # reference must not change the external profile's default mix.
        profile = self.render(target, ("noise-profile",), *band, *options, "--channel", "SL")
        self.assertEqual(profile["noise-profile"], expected["noise-profile"])
        self.assertEqual(external.read_bytes(), reference)
        self.assertEqual(actual["audio"][44:], struct.pack("<126i", *dry[113:239]))
        return actual

    def test_default_external_mix_and_precisions(self):
        for width, valid, count in [(8, 8, 1), (16, 16, 2), (24, 20, 6), (32, 24, 3)]:
            with self.subTest(width=width, valid=valid):
                ref = signals(405 + width, count, 93, valid)
                self.check(ref, width, valid, mask=0x60f if count == 6 else 0,
                           rf64=width in (8, 24))

    def test_named_and_numbered_channels_in_reference_coordinates(self):
        ref = signals(73, 6, 427, 24)
        rows = []
        for mode in ("sR", 6, "fc", 3, "mix"):
            with self.subTest(mode=mode):
                exports = self.check(ref, 24, 24, mode, (299, 406), mask=0x60f,
                                     pair=(2, 5), target_mode="FR")
                rows.append(exports["noise-profile"])
        self.assertEqual(rows[0], rows[1])
        self.assertEqual(rows[2], rows[3])
        self.assertEqual(len(set(rows)), 3)

    def test_reference_mid_side_and_reversed_target_pair(self):
        ref = signals(781, 2, 390, 32)
        results = {}
        for mode in ("mid", "side", 1, 2):
            with self.subTest(mode=mode):
                out = self.check(ref, 32, 32, mode, (261, 357), mask=3,
                                 pair=(3, 6), target_mode="mid", band=())
                results[mode] = out["noise-profile"]
        self.assertEqual(len(set(results.values())), len(results))

    def test_null_side_equals_unmodified_band_render(self):
        channel = signals(428, 1, 83, 16)[0]
        out = self.check([channel, channel], 16, 16, "side", pair=(4, 1))
        rows = list(csv.DictReader(io.StringIO(out["noise-profile"].decode("ascii"))))
        self.assertTrue(rows)
        self.assertTrue(all(float(row["mean_power"]) == 0 for row in rows))
        baseline = self.render(self.root / "target.wav", ("band-audio",), *BAND,
                               "--channel", "side", "--pair", "4,1", "--band-gain-db", -2.25)
        self.assertEqual(out["band-audio"], baseline["band-audio"])

    def test_in_file_ranges_keep_the_target_signal_selection(self):
        for bits in (8, 16, 24, 32):
            with self.subTest(bits=bits):
                source = signals(814, 2, 263, bits)
                path = self.save("main.wav", recording(source, bits, bits))
                extracted = self.save("channel two.wav", recording([source[1][9:103]]))
                flags = ("--channel", 2, "--noise-factor", .4, "--reduction-db", 9)
                original = self.render(path, PRIMARY, *flags, "--noise-range", "9:103")
                with_file = self.render(path, PRIMARY, *flags, "--noise-file", extracted)
                for key in PRIMARY:
                    self.assertEqual(with_file[key], original[key], key)
                alone = self.render(path, ("band-audio",), *flags, "--noise-file", extracted)
                self.assertEqual(alone["band-audio"], original["band-audio"])


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
