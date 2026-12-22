"""Black-box checks for the distributed command, using only the standard library."""

import csv
import math
import os
from pathlib import Path
import random
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
COLUMNS = "frame,start_sample,time_s,bin,frequency_hz,amplitude,dbfs".split(",")
PCM_GUID = bytes.fromhex("01000000 0000 1000 8000 00aa00389b71")


def chunk(tag, data):
    return tag + struct.pack("<I", len(data)) + data + b"\x00" * (len(data) % 2)


def wav(*chunks):
    payload = b"WAVE" + b"".join(chunks)
    return b"RIFF" + struct.pack("<I", len(payload)) + payload


def fmt(bits=16, channels=1, rate=8000, tag=1, align=None, speed=None, extra=b""):
    if align is None:
        align = channels * ((bits + 7) // 8)
    if speed is None:
        speed = rate * align
    fields = struct.pack("<HHIIHH", tag, channels, rate, speed, align, bits)
    return chunk(b"fmt ", fields + extra)


def extensible(valid=24, guid=PCM_GUID):
    extension = struct.pack("<HHI", 22, valid, 4) + guid
    return fmt(bits=24, tag=0xFFFE, extra=extension)


def pcm(samples, bits=16):
    # Use explicit little-endian encoding, including packed 3-byte samples.
    values = (int(x) + (128 if bits == 8 else 0) for x in samples)
    return chunk(b"data", b"".join(
        x.to_bytes(bits // 8, "little", signed=bits != 8) for x in values
    ))


def read_csv(path):
    with path.open(encoding="utf-8", newline="") as stream:
        reader = csv.DictReader(stream)
        return reader.fieldnames, list(reader)


def read_rgb(test, path, *, min_idats=1):
    """Check the PNG containers and decode filter-0 scanlines independently."""
    png = path.read_bytes()
    test.assertEqual(png[:8], b"\x89PNG\r\n\x1a\n")
    pos = 8
    tags = []
    compressed = bytearray()
    while pos < len(png):
        size, tag = struct.unpack_from(">I4s", png, pos)
        end = pos + 8 + size
        test.assertLessEqual(end + 4, len(png))
        test.assertEqual(zlib.crc32(png[pos + 4:end]), struct.unpack_from(">I", png, end)[0])
        data = png[pos + 8:end]
        tags.append(tag)
        if tag == b"IHDR":
            width, height, *format_fields = struct.unpack(">IIBBBBB", data)
            test.assertEqual(format_fields, [8, 2, 0, 0, 0])
        elif tag == b"IDAT":
            compressed.extend(data)
        elif tag == b"IEND":
            test.assertEqual(data, b"")
            test.assertEqual(end + 4, len(png))
        pos = end + 4

    test.assertEqual(tags[0], b"IHDR")
    test.assertEqual(tags.count(b"IHDR"), 1)
    test.assertGreaterEqual(tags.count(b"IDAT"), min_idats)
    start = tags.index(b"IDAT")
    test.assertEqual(tags[start:start + tags.count(b"IDAT")], [b"IDAT"] * tags.count(b"IDAT"))
    test.assertEqual(tags[-1], b"IEND")
    decoder = zlib.decompressobj()
    raw = decoder.decompress(compressed) + decoder.flush()
    test.assertTrue(decoder.eof)
    test.assertFalse(decoder.unused_data)
    stride = 1 + 3 * width
    test.assertEqual(len(raw), stride * height)
    rows = []
    for offset in range(0, len(raw), stride):
        test.assertEqual(raw[offset], 0)
        rows.append(list(struct.iter_unpack("BBB", raw[offset + 1:offset + stride])))
    return rows


class CommandTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="sweepglass tests ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "sound clip.wav"
        self.source.write_bytes(wav(fmt(), pcm([8192] * 64)))
        self.out = self.root / "result.csv"
        self.image = self.root / "picture.png"

    def invoke(self, *args, codes=(0,)):
        result = subprocess.run(
            [str(BINARY), *map(str, args)], cwd=self.root, timeout=10,
            capture_output=True, text=True,
        )
        self.assertIn(result.returncode, codes,
                      f"{result.args!r} returned {result.returncode}\n"
                      f"stdout: {result.stdout}\nstderr: {result.stderr}")
        if result.returncode:
            self.assertTrue(result.stderr.strip(), "expected an error on stderr")
        return result.stdout

    def test_help_and_version(self):
        help_text = self.invoke("--help")
        for option in ("--fft", "--hop", "--channel", "--floor-db", "--top",
                       "--png", "--peaks", "--spectrum", "--force", "--quiet",
                       "--max-width", "--max-height"):
            self.assertIn(option, help_text)
        self.assertRegex(self.invoke("--version"), r"\d+\.\d+")

    def test_info_flags_respect_positional_paths_and_do_not_export(self):
        self.assertEqual(self.invoke(self.source, "--png", self.image, "--help"), self.invoke("-h"))
        self.assertEqual(self.invoke(self.source, "--version"), self.invoke("--version"))
        self.assertFalse(self.image.exists())
        for name in ("--help", "--version", "-h"):
            with self.subTest(name=name):
                (self.root / name).write_bytes(self.source.read_bytes())
                self.invoke("--peaks", self.out, "--force", "--", name)
                self.assertTrue(self.out.read_text().startswith("frame,"))
        self.invoke(self.source, "--peaks", "-h", "--force")
        self.assertTrue((self.root / "-h").read_text().startswith("frame,"))

    def test_invalid_channel_explains_all_selection_modes(self):
        result = subprocess.run([str(BINARY), str(self.source), "--channel", "left", "--inspect"],
                                cwd=self.root, capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 2)
        for expected in ("--channel", "mix", "mid", "side", "1"):
            self.assertIn(expected, result.stderr)

    def test_default_resolution_and_summary(self):
        self.source.write_bytes(wav(fmt(), pcm([8192] * 3072)))
        summary = self.invoke(self.source, "--png", self.image, "--peaks", self.out)
        self.assertIn("8000 Hz", summary)
        self.assertIn("3 frames", summary)
        self.assertIn("1025 bins", summary)
        pixels = read_rgb(self, self.image)
        self.assertEqual((len(pixels), len(pixels[0])), (1025, 3))
        _, rows = read_csv(self.out)
        self.assertEqual([int(r["start_sample"]) for r in rows], [0, 512, 1024])

    def test_quiet_all_exports_and_dashed_filename(self):
        dashed = self.root / "--test.wav"
        self.source.rename(dashed)
        spectrum = self.root / "all bins.csv"
        command = ("--quiet", "--png", self.image, "--peaks", self.out, "--spectrum",
                   spectrum, "--fft", 16, "--hop", 16, "--", dashed.name)
        self.assertEqual(self.invoke(*command), "")
        self.assertEqual(len(read_csv(self.out)[1]), 4)
        self.assertEqual(len(read_csv(spectrum)[1]), 4 * 9)
        original = [p.read_bytes() for p in (self.image, self.out, spectrum)]
        self.assertIn(b"Description\0", original[0])
        self.assertNotIn(dashed.name.encode(), original[0])
        self.assertEqual(self.invoke("--force", *command), "")
        self.assertEqual([p.read_bytes() for p in (self.image, self.out, spectrum)], original)

    def test_invalid_invocations(self):
        for args in ((), (self.source,), ("--png", self.image),
                     (self.source, "--peaks"), (self.source, self.source, "--png", self.image),
                     (self.source, "--png", self.image, "--quiet", "--quiet"),
                     (self.source, "--png", "--peaks", self.out),
                     (self.source, "--png", self.image, "--max-height", 0),
                     (self.source, "--png", self.image, "--max-width", 1048577)):
            with self.subTest(args=args):
                self.invoke(*args, codes=(2,))
                self.assertFalse(self.image.exists())
        for option, value in (
            ("--fft", "15"), ("--fft", "96"), ("--fft", "131072"),
            ("--fft", "128junk"), ("--fft", "18446744073709551616"),
            ("--hop", "0"), ("--hop", "-1"), ("--top", "0"),
            ("--channel", "0"), ("--channel", "left"),
            ("--floor-db", "nan"), ("--floor-db", "-inf"),
            ("--floor-db", "-55.1x"), ("--floor-db", "0"), ("--floor-db", "-240.001"),
            ("--max-width", "3"), ("--unknown", "test"),
        ):
            with self.subTest(option=option, value=value):
                self.invoke(self.source, "--peaks", self.out, option, value, codes=(2,))
                self.assertFalse(self.out.exists())
        self.invoke(self.source, "--peaks", self.out, "--fft", 16, "--hop", 17, codes=(2,))
        self.assertFalse(self.out.exists())

    def test_pcm_widths_and_sign_extension(self):
        for bits in (8, 16, 24, 32):
            with self.subTest(bits=bits):
                scale = 1 << (bits - 1)
                levels = [-scale, -scale // 2 + 1, 0, 1, scale - 1]
                samples = [x for x in levels for _ in range(16)]
                self.source.write_bytes(wav(fmt(bits), pcm(samples, bits)))
                self.invoke(self.source, "--fft", 16, "--hop", 16, "--spectrum", self.out)
                fields, rows = read_csv(self.out)
                self.assertEqual(fields, COLUMNS)
                self.assertEqual(len(rows), 9 * len(levels))
                dc = [float(r["amplitude"]) for r in rows if r["bin"] == "0"]
                self.assertEqual(len(dc), len(levels))
                for measured, sample in zip(dc, levels):
                    self.assertAlmostEqual(measured, abs(sample) / scale, delta=1e-10)
                self.out.unlink()

    def test_extensible_and_odd_chunks(self):
        self.source.write_bytes(wav(
            chunk(b"JUNK", b"xyz"), extensible(), chunk(b"abcd", b"!"),
            pcm([-(1 << 21)] * 16, 24), chunk(b"TAIL", b"end"),
        ))
        self.invoke(self.source, "--fft", 16, "--spectrum", self.out)
        _, rows = read_csv(self.out)
        self.assertEqual(len(rows), 9)
        self.assertAlmostEqual(float(rows[0]["amplitude"]), .25, delta=1e-10)

    def test_final_unpadded_u8_and_zero_length_format_extension(self):
        # Some WAV writers omit the pad only when odd-sized data ends the file.
        self.source.write_bytes(wav(fmt(8, extra=b"\0\0"), pcm([64] * 17, 8)[:-1]))
        self.invoke(self.source, "--fft", 16, "--hop", 1, "--peaks", self.out)
        _, rows = read_csv(self.out)
        self.assertEqual([int(r["start_sample"]) for r in rows], [0, 1])
        for row in rows:
            self.assertAlmostEqual(float(row["amplitude"]), .5, delta=1e-10)

    def test_large_packed_multichannel_input(self):
        # Nine bytes per sample frame do not divide a 64 KiB decoder buffer.
        n = 65536

        def block(value):
            frame = b"".join(v.to_bytes(3, "little", signed=True) for v in (1, 2, value))
            return frame * n

        payload = block(-(1 << 20)) + block(3 << 20)
        self.source.write_bytes(wav(fmt(24, 3), chunk(b"data", payload)))
        self.invoke(self.source, "--fft", n, "--hop", n, "--channel", 3,
                    "--peaks", self.out, "--top", 1)
        _, rows = read_csv(self.out)
        self.assertEqual([int(r["start_sample"]) for r in rows], [0, n])
        for row, level in zip(rows, (.125, .375)):
            self.assertEqual(row["bin"], "0")
            self.assertAlmostEqual(float(row["amplitude"]), level, delta=1e-10)

    def test_stereo_channel_choice_and_mean(self):
        self.source.write_bytes(wav(fmt(channels=2), pcm([24576, -8192] * 32)))
        for channel, expected in (("mix", .25), (1, .75), (2, .25)):
            with self.subTest(channel=channel):
                self.invoke(self.source, "--fft", 32, "--channel", channel, "--spectrum", self.out)
                _, rows = read_csv(self.out)
                self.assertEqual(len(rows), 17)
                self.assertAlmostEqual(float(rows[0]["amplitude"]), expected, delta=1e-10)
                self.out.unlink()
        self.invoke(self.source, "--channel", 3, "--png", self.image, codes=(1, 2))
        self.assertFalse(self.image.exists())

    def test_image_orientation_and_timeline(self):
        # Separated tones prevent the adjacent-bin tie seen for Hann-windowed DC.
        def tone(k):
            return [round(29000 * math.cos(2 * math.pi * k * i / 32)) for i in range(32)]

        self.source.write_bytes(wav(fmt(), pcm(tone(3) + [0] * 32 + tone(11) + [0] * 31)))
        self.invoke(self.source, "--png", self.image, "--peaks", self.out,
                    "--fft", 32, "--hop", 32, "--top", 1, "--floor-db", -60)
        pixels = read_rgb(self, self.image)
        self.assertEqual((len(pixels), len(pixels[0])), (17, 3))
        dark = pixels[0][1]
        self.assertTrue(all(row[1] == dark for row in pixels))
        for x, k in ((0, 3), (2, 11)):
            brightness = [sum(row[x]) for row in pixels]
            self.assertGreater(brightness[16 - k], sum(dark))
            self.assertEqual(brightness.index(max(brightness)), 16 - k)
        fields, rows = read_csv(self.out)
        self.assertEqual(fields, COLUMNS + ["rank"])
        self.assertEqual([(r["frame"], r["bin"], r["rank"]) for r in rows],
                         [("0", "3", "1"), ("2", "11", "1")])

    def test_image_size_limits_preserve_transients_and_csv(self):
        samples = []
        for k in (0, 3, 11, 0, 5):
            samples.extend(round(24576 * math.sin(2 * math.pi * k * i / 32))
                           for i in range(32))
        self.source.write_bytes(wav(fmt(), pcm(samples)))
        command = (self.source, "--fft", 32, "--hop", 32, "--png", self.image,
                   "--peaks", self.out, "--floor-db", -50)
        self.invoke(*command)
        full = read_rgb(self, self.image)
        original_csv = self.out.read_bytes()
        self.invoke(*command, "--force", "--max-width", 3, "--max-height", 6)
        small = read_rgb(self, self.image)
        self.assertEqual((len(small), len(small[0])), (6, 3))
        # Derive the expected peak hold using the full-resolution pixel values.
        expected = [[0] * 3 for _ in range(6)]
        for k, row in enumerate(reversed(full)):
            y = 5 - k * 6 // 17
            for frame, color in enumerate(row):
                x = frame * 3 // 5
                expected[y][x] = max(expected[y][x], sum(color))
        self.assertEqual([[sum(color) for color in row] for row in small], expected)
        self.assertEqual(self.out.read_bytes(), original_csv)

    def test_large_noisy_image(self):
        # Enough distinct colors to exercise streaming through multiple IDATs.
        raw = random.Random(431).randbytes(256 * 1024)
        self.source.write_bytes(wav(fmt(8), chunk(b"data", raw)))
        self.invoke(self.source, "--fft", 256, "--hop", 256, "--png", self.image)
        rows = read_rgb(self, self.image, min_idats=2)
        self.assertEqual((len(rows), len(rows[0])), (129, 1024))

    def test_reject_oversized_image(self):
        # 4097 frames times 32769 bins exceeds the 128 Mi-pixel cap.
        self.source.write_bytes(wav(fmt(8), chunk(b"data", b"\x80" * (65536 + 4096))))
        self.invoke(self.source, "--fft", 65536, "--hop", 1, "--png", self.image, codes=(1,))
        self.assertEqual(set(self.root.iterdir()), {self.source})

    def test_short_file_is_padded_once(self):
        # The odd-length 8-bit data chunk needs its own RIFF padding byte.
        self.source.write_bytes(wav(fmt(8), pcm([64] * 9, 8)))
        self.invoke(self.source, "--fft", 16, "--hop", 1, "--png", self.image,
                    "--spectrum", self.out)
        pixels = read_rgb(self, self.image)
        self.assertEqual((len(pixels), len(pixels[0])), (9, 1))
        _, rows = read_csv(self.out)
        self.assertEqual(len(rows), 9)
        # Sum of Hann weights n=0..8 is 4.5. The remaining seven samples are zero.
        self.assertAlmostEqual(float(rows[0]["amplitude"]), 0.5 * 4.5 / 8, delta=1e-10)

    def test_reject_invalid_wave_files_without_writing(self):
        data = pcm([0] * 48)
        valid = wav(fmt(), data)
        bad = {
            "empty file": b"",
            "not RIFF": b"RIFX" + valid[4:],
            "not WAVE": valid[:8] + b"AVI " + valid[12:],
            "truncated data": valid[:-1],
            "partial chunk header": wav(fmt(), b"data"),
            "oversized data": wav(fmt(), b"data\xff\xff\xff\xff"),
            "missing fmt": wav(data),
            "extra bytes outside RIFF": valid + b"junk",
            "duplicate fmt": wav(fmt(), fmt(), data),
            "duplicate data": wav(fmt(), data, data),
            "truncated trailing chunk": wav(fmt(), data, b"JUNK\x01\x00\x00\x00"),
            "missing trailing pad": wav(fmt(), data, chunk(b"JUNK", b"a")[:-1]),
            "missing data": wav(fmt()),
            "empty data": wav(fmt(), pcm([])),
            "partial sample": wav(fmt(), chunk(b"data", b"\x00" * 3)),
            "partial stereo frame": wav(fmt(channels=2), pcm([1] * 33)),
            "short fmt": wav(chunk(b"fmt ", b"\x01\x00"), data),
            "float input": wav(fmt(bits=32, tag=3), data),
            "unsupported width": wav(fmt(bits=12), data),
            "zero rate": wav(fmt(rate=0), data),
            "zero channels": wav(fmt(channels=0), data),
            "wrong byte rate": wav(fmt(speed=1), data),
            "wrapped byte rate": wav(fmt(rate=(1 << 31) + 1, speed=2), data),
            "overlong extension": wav(fmt(extra=b"\x08\x00"), data),
            "wrong block alignment": wav(fmt(align=1), data),
            "short extension": wav(fmt(tag=0xFFFE, extra=b"\x16\x00"), data),
            "too many valid bits": wav(extensible(valid=25), data),
            "zero valid bits": wav(extensible(valid=0), data),
            "wrong GUID": wav(extensible(guid=PCM_GUID[:-1] + b"\x00"), data),
        }
        for reason, contents in bad.items():
            with self.subTest(reason=reason):
                self.source.write_bytes(contents)
                self.invoke(self.source, "--peaks", self.out, "--png", self.image, codes=(1,))
                self.assertEqual(set(self.root.iterdir()), {self.source})
                self.assertEqual(self.source.read_bytes(), contents)

    def test_missing_input_and_inaccessible_output(self):
        self.invoke(self.root / "missing.wav", "--peaks", self.out, codes=(1,))
        self.invoke(self.source, "--peaks", self.out, "--png", self.root / "absent" / "file.png",
                    codes=(1,))
        self.invoke(self.source, "--png", self.root, "--force", codes=(1,))
        self.assertEqual(set(self.root.iterdir()), {self.source})

    def test_overwrite_is_explicit_and_failure_preserves_files(self):
        original = b"previous export\n"
        self.out.write_bytes(original)
        self.invoke(self.source, "--png", self.image, "--peaks", self.out, codes=(1,))
        self.assertEqual(self.out.read_bytes(), original)
        self.assertFalse(self.image.exists())
        self.invoke(self.source, "--force", "--peaks", self.out,
                    "--png", self.root / "missing" / "image.png", codes=(1,))
        self.assertEqual(self.out.read_bytes(), original)
        self.invoke(self.source, "--peaks", self.out, "--force")
        self.assertEqual(read_csv(self.out)[0], COLUMNS + ["rank"])
        self.assertEqual(set(self.root.iterdir()), {self.source, self.out})

    def test_output_aliases(self):
        original = self.source.read_bytes()
        self.invoke(self.source, "--png", self.source.name, "--force", codes=(1, 2))
        self.assertEqual(self.source.read_bytes(), original)
        self.invoke(self.source, "--png", self.out, "--peaks", "./result.csv",
                    "--force", codes=(1, 2))
        self.assertEqual(set(self.root.iterdir()), {self.source})

    def test_output_hardlink_aliases(self):
        self.out.write_bytes(b"keep both paths")
        try:
            os.link(self.out, self.image)
        except (OSError, NotImplementedError) as error:
            self.skipTest(str(error))
        self.invoke(self.source, "--png", self.image, "--peaks", self.out,
                    "--force", codes=(1, 2))
        self.assertTrue(self.out.samefile(self.image))
        self.assertEqual(self.out.read_bytes(), b"keep both paths")

    def test_input_link_aliases(self):
        for link in (os.link, os.symlink):
            with self.subTest(kind=link.__name__):
                original = self.source.read_bytes()
                try:
                    link(self.source, self.out)
                except (OSError, NotImplementedError) as error:
                    self.skipTest(str(error))
                self.invoke(self.source, "--peaks", self.out, "--force", codes=(1, 2))
                self.assertEqual(self.source.read_bytes(), original)
                self.assertTrue(self.source.samefile(self.out))
                self.out.unlink()


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
