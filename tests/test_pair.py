"""Compare ordered channel pairs with physically extracted stereo recordings."""

import csv
import io
from pathlib import Path
import random
import struct
import subprocess
import sys
import tempfile
import unittest
import wave


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
PAIR = ("stereo", "delay", "coherence", "aligned-audio")
SIGNAL = ("audio", "band-audio", "spectrum", "peaks", "psd", "features", "envelope")
MASK = 0x60F  # FL FR FC LFE SL SR
GRID = ("--fft", 64, "--window", 32, "--hop", 9, "--start-sample", 11, "--end-sample", 156)


def chunk(name, payload):
    return name + struct.pack("<I", len(payload)) + payload + b"\0" * (len(payload) % 2)


def rows(data):
    return list(csv.DictReader(io.StringIO(data.decode("ascii"))))


def codes(data, channels):
    with wave.open(io.BytesIO(data), "rb") as file:
        if (file.getnchannels(), file.getsampwidth()) != (channels, 4):
            raise AssertionError(file.getparams())
        return list(struct.iter_unpack("<" + channels * "i", file.readframes(file.getnframes())))


def samples(bits, channels, length=185):
    rng = random.Random(bits * 351 + channels)
    bound = 1 << (bits - 1)
    return [[rng.randrange(-bound, bound) for _ in range(length)] for _ in range(channels)]


class PairTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="sweepglass pair ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / "multichannel.wav"
        self.extracted = self.root / "isolated stereo.wav"

    def write(self, channels, bits, *, valid=None, mask=None, rate=8000):
        self.assertEqual(len(set(map(len, channels))), 1)
        self.channels = channels
        self.valid = bits if valid is None else valid
        self.rate = rate
        extended = valid is not None or mask is not None
        stride = len(channels) * (bits // 8)
        fmt = struct.pack("<HHIIHH", 0xfffe if extended else 1, len(channels), rate,
                          rate * stride, stride, bits)
        if extended:
            fmt += struct.pack("<HHI", 22, self.valid, mask or 0)
            fmt += bytes.fromhex("01000000 0000 1000 8000 00aa00389b71")
        raw = b"".join(((v << (bits - self.valid)) + (128 if bits == 8 else 0))
                       .to_bytes(bits // 8, "little", signed=bits != 8)
                       for frame in zip(*channels) for v in frame)
        body = b"WAVE" + chunk(b"fmt ", fmt) + chunk(b"data", raw)
        self.source.write_bytes(b"RIFF" + struct.pack("<I", len(body)) + body)

    def extract(self, left, right):
        # Prepare a conventional mask-free file by hand, independent of the
        # CLI's reader, channel selection and aligned-audio export.
        a, b = self.channels[left - 1], self.channels[right - 1]
        shift = 32 - self.valid
        with wave.open(str(self.extracted), "wb") as file:
            file.setparams((2, 4, self.rate, len(a), "NONE", "not compressed"))
            file.writeframes(b"".join(struct.pack("<ii", x << shift, y << shift) for x, y in zip(a, b)))

    def export(self, source, names, options, pair=None):
        with tempfile.TemporaryDirectory(dir=self.root) as tmp:
            targets = {key: Path(tmp) / (key + ".out") for key in names}
            cmd = [BINARY, source, "--quiet", *options]
            if pair is not None:
                cmd.extend(["--pair", pair])
            for key, path in targets.items():
                cmd.extend(["--" + key, path])
            result = subprocess.run(list(map(str, cmd)), cwd=self.root, timeout=30, capture_output=True)
            self.assertEqual(result.returncode, 0, f"{result.args!r}\n{result.stderr!r}")
            return {name: path.read_bytes() for name, path in targets.items()}

    def compare(self, selection, left, right, names, options):
        self.extract(left, right)
        expected = self.export(self.extracted, names, options)
        actual = self.export(self.source, names, options, selection)
        for name in names:
            self.assertTrue(actual[name] == expected[name], f"{selection}: --{name} differs")
        return actual

    def test_ordered_subsets_all_container_widths(self):
        for bits, count, a, b in ((8, 4, 4, 1), (16, 5, 3, 5), (24, 6, 6, 3), (32, 7, 2, 7)):
            with self.subTest(bits=bits):
                x = samples(bits, count)
                x[a - 1][11], x[b - 1][19] = -(1 << (bits - 1)), -(1 << (bits - 1))
                self.write(x, bits, rate=44100)
                options = (*GRID, "--channel", "side", "--phase", "--lag-samples", -5,
                           "--invert-right", "--min-hz", 800, "--max-hz", 16400, "--max-lag", 10)
                self.compare(f"{a},{b}", a, b, PAIR + SIGNAL, options)

    def test_sparse_mask_aliases_and_reduced_precision(self):
        for bits, valid in ((8, 5), (16, 11), (24, 20), (32, 24)):
            with self.subTest(bits=bits, valid=valid):
                self.write(samples(valid, 6), bits, valid=valid, mask=MASK)
                options = (*GRID, "--channel", "mid", "--lag-samples", 7)
                expected = self.compare("Sr,fC", 6, 3, PAIR + SIGNAL, options)
                for alias in ("6,3", "sR,3", "6,fc"):
                    other = self.export(self.source, PAIR + SIGNAL, options, alias)
                    for name in expected:
                        self.assertTrue(expected[name] == other[name], (alias, name))

    def test_each_consumer_can_select_the_pair_independently(self):
        self.write(samples(16, 6), 16, mask=MASK)
        for name in PAIR:
            with self.subTest(output=name):
                self.compare("fl,SR", 1, 6, (name,), GRID)
        # Mid and side must work even if no two-channel export is requested.
        for mode in ("mid", "side"):
            for names in (("audio",), ("spectrum", "features", "band-audio"), ("envelope",)):
                with self.subTest(mode=mode, outputs=names):
                    self.compare("4,2", 4, 2, names, (*GRID, "--channel", mode))

    def test_stereo_reversal_swaps_powers_and_conjugates_cross_spectrum(self):
        self.write(samples(16, 2), 16, mask=3)
        options = (*GRID, "--channel", "side")
        names = PAIR + ("audio",)
        ordinary = self.export(self.source, names, options)
        reversed_pair = self.compare("fr,FL", 2, 1, names, options)
        a, b = rows(ordinary["coherence"]), rows(reversed_pair["coherence"])
        self.assertTrue(any(abs(float(row["cross_imag_per_hz"])) > 1e-9 for row in a))
        for direct, reverse in zip(a, b):
            for key, swapped in (("left_psd_per_hz", "right_psd_per_hz"),
                                 ("right_psd_per_hz", "left_psd_per_hz"),
                                 ("cross_real_per_hz", "cross_real_per_hz")):
                self.assertAlmostEqual(float(direct[key]), float(reverse[swapped]), delta=1e-16)
            self.assertAlmostEqual(float(direct["cross_imag_per_hz"]),
                                   -float(reverse["cross_imag_per_hz"]), delta=1e-16)
        self.assertEqual(codes(reversed_pair["aligned-audio"], 2),
                         [(r, l) for l, r in codes(ordinary["aligned-audio"], 2)])
        self.assertEqual(codes(reversed_pair["audio"], 1), [(-v,) for v, in codes(ordinary["audio"], 1)])
        for before, after in zip(rows(ordinary["delay"]), rows(reversed_pair["delay"])):
            self.assertEqual(int(before["lag_samples"]), -int(after["lag_samples"]))

    def test_mix_speaker_number_and_meters_keep_the_whole_source(self):
        x = samples(20, 6)
        x[0][13:22] = [-524288] * 9
        x[3][32:49] = [524287] * 17
        x[4][11:156] = [0] * 145
        self.write(x, 24, valid=20, mask=MASK)
        outputs = SIGNAL + ("channel-stats",)
        for channel, index in (("mix", None), ("LFE", 3), (2, 1), ("sR", 5)):
            with self.subTest(channel=channel):
                options = (*GRID, "--channel", channel, "--phase")
                plain = self.export(self.source, outputs, options)
                selected = self.export(self.source, PAIR + outputs, options, "6,3")
                for key in outputs:
                    self.assertTrue(selected[key] == plain[key], (channel, key))
                meters = rows(selected["channel-stats"])
                self.assertEqual([r["speaker"] for r in meters], ["FL", "FR", "FC", "LFE", "SL", "SR"])
                self.assertEqual(int(meters[0]["negative_rail_samples"]), 9)
                self.assertEqual(int(meters[3]["positive_rail_samples"]), 17)
                self.assertEqual(int(meters[4]["zero_samples"]), 145)
                if index is None:
                    # Six-channel average rounded from unscaled integer sums.
                    expected = [round((sum(frame) << 12) / 6) for frame in zip(*x)]
                else:
                    expected = [v << 12 for v in x[index]]
                self.assertEqual(codes(selected["audio"], 1), [(v,) for v in expected[11:156]])

    def test_delay_sign_and_alignment_change_with_pair_order(self):
        x = samples(16, 6)
        rng = random.Random(130)
        half = [rng.randrange(-24000, 24000) for _ in range(30)]
        packet = half + [-s for s in half]
        rng.shuffle(packet)
        # The fractional seconds below select [11,139) at 8 kHz. Within
        # that region FC is delayed by eleven samples and inverted vs SR.
        for i in (2, 5):
            x[i][11:139] = [0] * 128
        x[5][30:90] = packet
        x[2][41:101] = [-s for s in packet]
        self.write(x, 16, mask=MASK)
        options = ("--start-s", ".001250001", "--end-s", ".017250001",
                   "--fft", 256, "--window", 128, "--hop", 32)
        for selector, a, b, delay in (("SR,FC", 6, 3, 11), ("3,6", 3, 6, -11)):
            with self.subTest(pair=selector):
                first = self.compare(selector, a, b, ("delay",), options)
                row, = rows(first["delay"])
                measured = int(row["lag_samples"])
                self.assertEqual(measured, delay)
                self.assertAlmostEqual(float(row["correlation"]), -1, delta=1e-12)
                result = self.compare(selector, a, b, PAIR,
                                      (*options, "--lag-samples", measured, "--invert-right"))
                self.assertEqual(result["delay"], first["delay"])
                aligned = codes(result["aligned-audio"], 2)
                self.assertEqual(len(aligned), 117)
                self.assertTrue(any(l for l, _ in aligned))
                self.assertTrue(all(l == r for l, r in aligned))

    def test_many_decoder_batches_and_short_padded_crop(self):
        # Six packed 24-bit channels cross a 64 KiB boundary after 3640
        # whole sample frames. Both the initial seek and output skew exceed it.
        self.write(samples(20, 6, 17731), 24, valid=20, mask=MASK, rate=48000)
        names = PAIR + ("audio", "features", "envelope")
        self.compare("SL,FR", 5, 2, names,
                     ("--channel", "side", "--start-sample", 3719, "--end-sample", 17432,
                      "--window", 2048, "--fft", 4096, "--hop", 769, "--lag-samples", -4113,
                      "--max-lag", 11, "--columns", 31))
        short = self.compare("LFE,FL", 4, 1, names,
                             ("--channel", "mid", "--start-sample", 4183, "--end-sample", 4190,
                              "--window", 64, "--fft", 128, "--hop", 19, "--lag-samples", 6))
        self.assertEqual(len(codes(short["aligned-audio"], 2)), 1)
        self.assertEqual(len(codes(short["audio"], 1)), 7)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
