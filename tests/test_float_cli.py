"""Opt-in IEEE WAV decoding, selection boundaries and output isolation."""

import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
FLAG = "--allow-float"
GRID = ("--fft", 256, "--window", 128, "--hop", 37)
CROP = ("--start-sample", 13, "--end-sample", 668)
PEERS = ("png", "plot", "peaks", "tracks", "features", "spectrum", "psd", "pitch",
         "events", "labels", "stereo", "coherence", "channel-stats", "waveform",
         "envelope", "delay", "bands", "band-plot", "flux", "onsets", "onset-labels",
         "harmonics", "notes", "note-labels", "midi", "cues", "audio", "aligned-audio",
         "noise-profile", "band-audio", "residual-audio")


def chunk(tag, data, size=None):
    return tag + struct.pack("<I", len(data) if size is None else size) + data + bytes(len(data) % 2)


def recording(bits=32, *, ext=False, tag=3, valid=None, channels=2, words=(), rf64=False,
              fact=False, count=1024):
    # Dyadic values are represented exactly by both PCM16 and IEEE. Patch
    # exceptional words as unsigned bytes so Python never quiets an sNaN.
    width = bits // 8
    stride = width * channels
    fmt = struct.pack("<HHIIHH", 0xfffe if ext else tag, channels, 8192, 8192 * stride, stride, bits)
    if ext:
        fmt += struct.pack("<HHII", 22, bits if valid is None else valid, (1 << channels) - 1, tag)
        fmt += bytes.fromhex("0000 1000 8000 00aa00389b71")
    body = chunk(b"fmt ", fmt)
    if fact:
        body += chunk(b"fact", struct.pack("<I", count))
    data = bytearray()
    for i in range(count):
        for channel in range(channels):
            value = (0, 8192, 16384, -4096, 0, -8192, -16384, 4096)[(i + 3 * channel) % 8]
            if tag == 1 and bits == 16:
                data.extend(struct.pack("<h", value))
            elif tag == 3 and bits in (32, 64):
                data.extend(struct.pack("<f" if bits == 32 else "<d", value / 32768))
            else:
                data.extend(bytes(width))
    for index, channel, word in words:
        position = index * stride + (channel - 1) * width
        data[position:position + width] = word.to_bytes(width, "little")
    body += chunk(b"data", data, 0xffffffff if rf64 else None)
    if rf64:
        fields = struct.pack("<QQQI", 40 + len(body), len(data), count, 0)
        return b"RF64" + bytes([255]) * 4 + b"WAVE" + chunk(b"ds64", fields) + body
    return chunk(b"RIFF", b"WAVE" + body)


def patterns(bits):
    one, infinity = ((0x3f800000, 0x7f800000) if bits == 32
                     else (0x3ff0000000000000, 0x7ff0000000000000))
    sign = 1 << (bits - 1)
    return {
        "positive overflow": one + 1, "negative overflow": sign + one + 1,
        "positive infinity": infinity, "negative infinity": sign + infinity,
        "quiet NaN": infinity + (1 << (22 if bits == 32 else 51)) + 5,
        "signaling NaN": infinity + 1, "negative signaling NaN": sign + infinity + 1,
    }


class FloatCliTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="IEEE reference ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "take.wav"
        self.source.write_bytes(recording())
        self.room = self.root / "background.wav"
        self.dest = self.root / "prior.csv"
        self.dest.write_bytes(b"prior result")

    def snapshot(self):
        state = {}
        for path in self.root.iterdir():
            stat = path.stat()
            data = path.read_bytes()
            state[path.name] = stat.st_ino, stat.st_size, stat.st_mtime_ns, data
        return state

    def invoke(self, *args, code=0):
        before = self.snapshot() if code or "--inspect" in args else None
        cmd = [BINARY, self.source, *args]
        p = subprocess.run(list(map(str, cmd)), cwd=self.root, capture_output=True,
                           text=True, timeout=20)
        self.assertEqual(p.returncode, code, f"{cmd!r}\n{p.stderr}")
        if before is not None:
            self.assertEqual(self.snapshot(), before)
        if code or "--quiet" in args:
            self.assertEqual(p.stdout, "")
        if code:
            self.assertIn("sweepglass:", p.stderr)
            self.assertNotIn(".sweepglass-", p.stderr)
            return p.stderr
        self.assertEqual(p.stderr, "")
        return p.stdout

    def export(self, names, *args, summary=False):
        with tempfile.TemporaryDirectory(dir=self.root) as folder:
            paths = {name: Path(folder) / name for name in names}
            flags = [item for name, path in paths.items() for item in ("--" + name, path)]
            text = self.invoke(*args, *flags, "--summary" if summary else "--quiet")
            self.assertEqual(set(Path(folder).iterdir()), set(paths.values()))
            data = {name: path.read_bytes() for name, path in paths.items()}
            return (data, text) if summary else data

    def test_float_requires_opt_in_and_records_encoding_only_in_inspect(self):
        self.assertIn(FLAG, subprocess.check_output([BINARY, "--help"], text=True, timeout=10))
        self.invoke(FLAG, FLAG, "--inspect", code=2)
        for bits in (32, 64):
            for ext in (False, True):
                with self.subTest(bits=bits, extensible=ext):
                    self.source.write_bytes(recording(bits, ext=ext))
                    self.invoke("--inspect", code=1)
                    self.invoke("--features", self.dest, "--force", "--summary", code=1)
                    info = json.loads(self.invoke(FLAG, "--inspect"))["input"]
                    self.assertEqual(info["encoding"], "ieee_float")
                    self.assertEqual((info["bits_per_sample"], info["valid_bits_per_sample"]), (bits, bits))
                    self.assertEqual(info["speakers"], ["FL", "FR"] if ext else None)
                    opts = (*GRID, *CROP, FLAG, "--channel", "FR" if ext else 2)
                    data, text = self.export(("audio", "features"), *opts, summary=True)
                    self.assertNotIn("encoding", json.loads(text))
                    self.assertEqual(len(data["audio"]), 44 + 655 * 4)
                    self.assertEqual(len(data["features"].splitlines()), 16)
        self.source.write_bytes(recording(64, ext=True, fact=True, rf64=True))
        info = json.loads(self.invoke("--inspect", FLAG))["input"]
        self.assertEqual((info["container"], info["encoding"]), ("RF64", "ieee_float"))
        self.export(("channel-stats", "audio"), FLAG, "--channel", "FL")

    def test_integer_pcm_is_unchanged_and_mixed_references_are_independent(self):
        self.source.write_bytes(recording(16, tag=1))
        self.room.write_bytes(recording(16, tag=1))
        opts = (*GRID, *CROP, "--channel", 1, "--noise-file", self.room, "--noise-channel", 2,
                "--noise-range", "704:990", "--noise-estimator", "robust")
        plan = self.invoke("--inspect", *opts)
        self.assertEqual(plan, self.invoke(FLAG, *opts, "--inspect"))
        for section in ("input", "noise_reference"):
            self.assertNotIn("encoding", json.loads(plan)[section])
        controls = (*opts, "--fundamental-hz", 256, "--reassign", "--reassign-image",
                    "--refine", "--phase", "--max-width", 8, "--columns", 31)
        original, report = self.export(PEERS, *controls, summary=True)
        self.assertEqual((original, report), self.export(PEERS, *controls, FLAG, summary=True))
        group = ("audio", "band-audio", "residual-audio", "noise-profile", "channel-stats",
                 "features", "aligned-audio", "stereo")
        for target, reference in ((16, 32), (64, 16), (32, 64)):
            with self.subTest(target=target, reference=reference):
                self.source.write_bytes(recording(target, tag=1 if target == 16 else 3))
                self.room.write_bytes(recording(reference, tag=1 if reference == 16 else 3))
                self.invoke(*opts, "--inspect", code=1)
                self.invoke(*opts, "--noise-profile", self.dest, "--force", code=1)
                info = json.loads(self.invoke(*opts, FLAG, "--inspect"))
                for key, bits in (("input", target), ("noise_reference", reference)):
                    self.assertEqual(info[key]["bits_per_sample"], bits)
                    if bits == 16:
                        self.assertNotIn("encoding", info[key])
                    else:
                        self.assertEqual(info[key]["encoding"], "ieee_float")
                mixed, text = self.export(group, *opts, FLAG, summary=True)
                self.assertEqual(text, report)
                for key in group:
                    self.assertEqual(mixed[key], original[key], key)

    def test_finite_rails_signed_zero_and_subnormals(self):
        for bits, one in ((32, 0x3f800000), (64, 0x3ff0000000000000)):
            sign = 1 << (bits - 1)
            words = [(13 + i, 1, word) for i, word in enumerate((one, one + sign, sign, 1, sign + 1))]
            self.source.write_bytes(recording(bits, ext=True, words=words))
            clips, report = self.export(("audio", "channel-stats"), FLAG, *CROP, "--channel", "FL",
                                        summary=True)
            stats = json.loads(report)["signal"]
            self.assertEqual((stats["minimum"], stats["maximum"], stats["peak_sample"]), (-1, 1, 13))
            self.assertEqual(struct.unpack_from("<5i", clips["audio"], 44),
                             ((1 << 31) - 1, -(1 << 31), 0, 0, 0))

    def test_invalid_words_in_unrouted_channels_are_identified_and_never_published(self):
        for bits in (32, 64):
            for kind, word in patterns(bits).items():
                with self.subTest(bits=bits, bad_value=kind):
                    self.source.write_bytes(recording(bits, words=[(361, 2, word)]))
                    self.invoke(FLAG, *GRID, *CROP, "--inspect")
                    error = self.invoke(FLAG, *GRID, *CROP, "--channel", 1, "--summary", "--force",
                                        "--spectrum", self.dest, "--png", "new.png", code=1)
                    self.assertIn("sample 361", error)
                    self.assertIn("channel 2", error)
        # Exercise the direct two-of-six route across a decoder buffer boundary.
        words = [(4707, 6, patterns(64)["signaling NaN"])]
        self.source.write_bytes(recording(64, channels=6, ext=True, count=5000, words=words))
        error = self.invoke(FLAG, "--start-sample", 17, "--channel", "side", "--pair", "FL,FR",
                            "--aligned-audio", "new.wav", "--quiet", code=1)
        self.assertIn("sample 4707", error)
        self.assertIn("channel 6", error)

    def test_selection_and_ignored_tail_validation_follow_decoded_frames(self):
        bad = patterns(32)["negative infinity"]
        self.source.write_bytes(recording(words=[(12, 1, bad), (668, 2, bad)]))
        self.invoke(FLAG, *GRID, *CROP, "--summary")
        # Only the first 646 selected samples are in complete FFT windows.
        self.source.write_bytes(recording(words=[(662, 2, bad)]))
        args = (FLAG, *GRID, *CROP, "--channel", 1)
        self.invoke(*args, "--inspect")
        self.export(("features", "spectrum"), *args)
        for output in (("--summary",), ("--channel-stats", "stats"), ("--audio", "clip.wav")):
            error = self.invoke(*args, *output, "--features", self.dest, "--force", code=1)
            self.assertIn("sample 662", error)
            self.assertIn("channel 2", error)

    def test_bad_external_reference_and_aliases_protect_the_whole_group(self):
        self.source.write_bytes(recording(16, tag=1))
        word = patterns(64)["positive overflow"]
        self.room.write_bytes(recording(64, ext=True, words=[(871, 2, word)]))
        args = (*GRID, *CROP, FLAG, "--noise-file", self.room, "--noise-channel", "FL")
        self.invoke(*args, "--inspect")
        group = ("--noise-profile", self.dest, "--force", "--band-audio", "processed.wav")
        error = self.invoke(*args, *group, "--summary", code=1)
        self.assertIn("sample 871", error)
        self.assertIn("channel 2", error)
        good = (*args, "--noise-range", "0:512")
        self.export(("noise-profile", "band-audio"), *good)
        for source in (self.source, self.room):
            self.invoke(*good, *group, "--features", source, code=1)

    def test_invalid_float_format_fields_remain_invalid_even_after_opt_in(self):
        for bits, ext, tag, valid in (
            (16, False, 3, None), (24, True, 3, 24), (64, False, 1, None),
            (32, True, 3, 24), (64, True, 3, 32), (32, True, 3, 0),
            (64, True, 3, 65), (32, True, 6, 32),
        ):
            with self.subTest(bits=bits, tag=tag, valid=valid, extensible=ext):
                self.source.write_bytes(recording(bits, ext=ext, tag=tag, valid=valid))
                self.invoke(FLAG, "--inspect", code=1)
                self.invoke(FLAG, "--force", "--peaks", self.dest, "--quiet", code=1)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
