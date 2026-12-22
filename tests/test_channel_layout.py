"""Speaker selection and PCM precision through the real Sweepglass CLI."""

import base64
import csv
import json
import math
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zlib


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
SPEAKERS = "FL FR FC LFE BL BR FLC FRC BC SL SR TC TFL TFC TFR TBL TBC TBR".split()
GUID = bytes.fromhex("01000000 0000 1000 8000 00aa00389b71")
RATE = 8192
COUNT = 320


def chunk(tag, payload, size=None):
    length = len(payload) if size is None else size
    return struct.pack("<4sI", tag, length) + payload + b"\0" * (len(payload) % 2)


def recording(channels, mask, bits=16, valid=None, *, rf64=False, corrupt=None):
    """Each stored channel has a different exactly representable 2048 Hz tone."""
    if valid is None:
        valid = bits
    width = bits // 8
    stride = channels * width
    tag = 1 if mask is None else 0xfffe
    fmt = struct.pack("<HHIIHH", tag, channels, RATE, RATE * stride, stride, bits)
    if mask is not None:
        fmt += struct.pack("<HHI", 22, valid, mask) + GUID

    data = bytearray()
    for i in range(COUNT):
        for index in range(1, channels + 1):
            # Low valid bit set on every nonzero sample. Left alignment leaves
            # precisely bits - valid zero bits below the useful precision.
            amplitude = (index << (valid - 7)) + 1
            value = (0, amplitude, 0, -amplitude)[i % 4] << (bits - valid)
            if (i, index) == corrupt:
                value |= 1
            if bits == 8:
                value += 128
            data.extend(value.to_bytes(width, "little", signed=bits != 8))
    body = chunk(b"JUNK", b"abc") + chunk(b"fmt ", fmt)
    body += chunk(b"data", data, 0xffffffff if rf64 else len(data))
    if rf64:
        fields = struct.pack("<QQQI", 4 + 36 + len(body), len(data), COUNT, 0)
        return b"RF64\xff\xff\xff\xffWAVE" + chunk(b"ds64", fields) + body
    return struct.pack("<4sI4s", b"RIFF", 4 + len(body), b"WAVE") + body


def png_scanlines(png):
    blocks = []
    cursor = 8
    while cursor < len(png):
        size, tag = struct.unpack_from(">I4s", png, cursor)
        if tag == b"IDAT":
            blocks.append(png[cursor + 8:cursor + 8 + size])
        cursor += size + 12
    return zlib.decompress(b"".join(blocks))


class ChannelLayoutTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="sweepglass channel layout ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "speaker test.wav"
        self.prior = self.root / "prior.csv"
        self.prior.write_bytes(b"existing analysis")

    def snapshot(self):
        return {p.name: (p.stat().st_ino, p.read_bytes()) for p in self.root.iterdir()}

    def invoke(self, *args, code=0):
        before = self.snapshot() if code else None
        cmd = [BINARY, self.source.name, "--fft", 64, "--hop", 32, *args]
        p = subprocess.run(list(map(str, cmd)), capture_output=True, text=True,
                           cwd=self.root, timeout=12)
        self.assertEqual(p.returncode, code, f"{cmd!r}\n{p.stderr}")
        if code or "--quiet" in args:
            self.assertEqual(p.stdout, "")
        if code:
            self.assertIn("sweepglass:", p.stderr)
            self.assertEqual(self.snapshot(), before)
        else:
            self.assertEqual(p.stderr, "")
        return p.stderr if code else p.stdout

    def inspect(self, channel="mix"):
        return json.loads(self.invoke("--inspect", "--channel", channel))

    def check_layout(self, bits, valid, mask, speakers):
        info = self.inspect()["input"]
        self.assertEqual(info["bits_per_sample"], bits)
        self.assertEqual(info["valid_bits_per_sample"], valid)
        self.assertIs(type(info["channel_mask"]), int)
        self.assertEqual(info["channel_mask"], mask)
        self.assertEqual(info["speakers"], speakers)

    def check_tone(self, channel, index, valid):
        self.invoke("--channel", channel, "--peaks", "tone.csv", "--top", 1,
                    "--force", "--quiet")
        with (self.root / "tone.csv").open(newline="", encoding="ascii") as stream:
            rows = list(csv.DictReader(stream))
        self.assertEqual(len(rows), 9)
        expected = index / 64 + math.ldexp(1.0, 1 - valid)
        for row in rows:
            self.assertEqual(float(row["frequency_hz"]), 2048)
            self.assertAlmostEqual(float(row["amplitude"]), expected, delta=1e-13)
        return rows

    def reject_channel(self, channel):
        self.invoke("--channel", channel, "--inspect", code=2)
        self.invoke("--channel", channel, "--quiet", "--force", "--features", self.prior,
                    "--png", "new.png", code=2)

    def test_all_named_speakers_and_canonical_labels(self):
        mask = (1 << 18) - 1
        self.source.write_bytes(recording(18, mask))
        self.check_layout(16, 16, mask, SPEAKERS)
        for index, label in enumerate(SPEAKERS, 1):
            with self.subTest(speaker=label):
                self.assertEqual(self.inspect(label.lower())["selection"]["channel"], label)
                named = self.check_tone(label.lower(), index, 16)
                self.assertEqual(named, self.check_tone(index, index, 16))

    def test_sparse_mask_high_unknown_bits_and_rf64(self):
        mask = (1 << 5) | (1 << 13) | (1 << 18) | (1 << 31)
        self.source.write_bytes(recording(4, mask, 24, 20, rf64=True))
        self.check_layout(24, 20, mask, ["BR", "TFC", None, None])
        self.assertEqual(self.inspect("tFc")["selection"]["channel"], "TFC")
        self.check_tone("bR", 1, 20)
        self.check_tone("TFC", 2, 20)
        self.check_tone(3, 3, 20)
        self.check_tone(4, 4, 20)
        self.reject_channel("FL")
        self.reject_channel("TFR")
        self.source.write_bytes(recording(32, 0xffffffff))
        self.check_layout(16, 16, 0xffffffff, SPEAKERS + [None] * 14)
        self.check_tone(32, 32, 16)

    def test_no_implied_speakers_on_ordinary_or_unspecified_stereo(self):
        for mask, bits in ((None, 8), (None, 16), (None, 24), (None, 32), (0, 24)):
            with self.subTest(mask=mask, bits=bits):
                self.source.write_bytes(recording(2, mask, bits))
                self.check_layout(bits, bits, 0, None)
                self.check_tone(2, 2, bits)
                self.assertEqual(self.inspect("side")["selection"]["channel"], "side")
                self.reject_channel("FL")
                self.reject_channel("fr")

    def test_invalid_masks_and_unknown_labels_preserve_other_outputs(self):
        for count, mask in ((2, 1), (1, 3), (3, 0x80000001), (2, 0x80000003)):
            with self.subTest(channels=count, mask=mask):
                self.source.write_bytes(recording(count, mask))
                self.invoke("--inspect", code=1)
                self.invoke("--force", "--features", self.prior, "--plot", "new.svg", code=1)
        self.source.write_bytes(recording(2, 3))
        for label in ("FC", "LFE", "left", "FL+FR", "FR1", "TFF", "FL ", "0x01"):
            with self.subTest(label=label):
                self.reject_channel(label)

    def test_left_aligned_samples_and_late_nonzero_padding(self):
        for bits, valid in ((8, 7), (16, 12), (24, 20), (32, 24)):
            with self.subTest(bits=bits, valid=valid):
                self.source.write_bytes(recording(2, 3, bits, valid))
                self.check_layout(bits, valid, 3, ["FL", "FR"])
                self.check_tone("FR", 2, valid)
                self.source.write_bytes(recording(2, 3, bits, valid, corrupt=(COUNT - 1, 2)))
                self.invoke("--channel", "FR", "--force", "--peaks", self.prior,
                            "--spectrum", "new.csv", "--quiet", code=1)

    def test_bad_padding_in_another_speaker_reports_absolute_sample_after_seek(self):
        self.source.write_bytes(recording(6, 0x60f, 24, 20, corrupt=(298, 3)))
        # Header-only planning and analysis of a clean excerpt remain usable.
        self.assertEqual(self.inspect("SR")["selection"]["channel"], "SR")
        self.invoke("--channel", "SR", "--end-sample", 256, "--features", "clean.csv")
        diagnostic = self.invoke("--channel", "SR", "--start-sample", 256,
                                 "--force", "--features", self.prior, code=1)
        self.assertIn("298", diagnostic)
        self.assertIn("channel 3", diagnostic)

    def test_mixed_exports_preserve_audio_and_show_selected_speaker(self):
        for mask, speakers, index, label in (
            (0x204, ["FC", "SL"], 2, "sL"),
            (0x60f, ["FL", "FR", "FC", "LFE", "SL", "SR"], 4, "lFe"),
        ):
            with self.subTest(mask=mask, channel=label):
                self.source.write_bytes(recording(len(speakers), mask, 24, 20))
                self.check_layout(24, 20, mask, speakers)
                self.assertEqual(self.inspect(label)["selection"]["channel"], speakers[index - 1])
                names = ["peaks", "tracks", "pitch", "features", "events", "psd", "spectrum"]
                if len(speakers) == 2:
                    names.append("stereo")
                flags = [item for name in names for item in ("--" + name, name + ".csv")]
                options = ("--start-sample", 5, "--end-sample", 284, "--quiet", "--force",
                           "--min-hz", 256, "--max-hz", 3584, "--log-frequency", "--refine",
                           "--overlay-tracks", 1, "--png", "image.png", "--plot", "chart.svg",
                           "--max-width", 5, "--max-height", 10, *flags)
                self.invoke("--channel", index, *options)
                expected = {name: (self.root / (name + ".csv")).read_bytes() for name in names}
                png = self.root / "image.png"
                reference_pixels = png_scanlines(png.read_bytes())
                for name in names:
                    (self.root / (name + ".csv")).unlink()
                self.invoke("--channel", label, *options)
                for name in names:
                    self.assertEqual((self.root / (name + ".csv")).read_bytes(), expected[name], name)
                image = png.read_bytes()
                self.assertEqual(png_scanlines(image), reference_pixels)
                caption = "channel " + label.upper()
                self.assertIn(caption.encode("ascii"), image)
                svg = ET.parse(self.root / "chart.svg")
                self.assertIn(caption, " ".join(svg.getroot().itertext()))
                node = svg.find(".//{http://www.w3.org/2000/svg}image")
                url = node.attrib["{http://www.w3.org/1999/xlink}href"]
                self.assertEqual(base64.b64decode(url.split(",", 1)[1], validate=True), image)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
