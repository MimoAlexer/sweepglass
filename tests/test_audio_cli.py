"""CLI planning, file safety and local interoperability for mono WAV export."""

import csv
import errno
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
import wave

try:
    import resource
except ImportError:
    resource = None


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
PEERS = ("png", "plot", "peaks", "tracks", "events", "labels", "pitch", "stereo",
         "features", "spectrum", "channel-stats", "envelope", "waveform", "psd")
LAST_RIFF = ((1 << 32) - 1 - 36) // 4
MAX_RATE = ((1 << 32) - 1) // 4
GRID = ("--fft", 64, "--hop", 23)
RANGE = ("--start-sample", 11, "--end-sample", 346)
# Defense in depth for the tiny end crop of the sparse input. A regression
# ignoring both selection bounds cannot create a full-length exported WAV.
LIMITED_EXEC = """
import os, resource, sys
soft, hard = resource.getrlimit(resource.RLIMIT_FSIZE)
limit = 65536 if soft == resource.RLIM_INFINITY else min(soft, 65536)
resource.setrlimit(resource.RLIMIT_FSIZE, (limit, hard))
os.execv(sys.argv[1], sys.argv[1:])
"""


def riff_prefix(count, rate):
    # Mono unsigned PCM8, even number of samples. Used to construct large
    # inputs without allocating a sample buffer or reading a sparse hole.
    return struct.pack("<4sI4s4sIHHIIHH4sI", b"RIFF", 36 + count, b"WAVE", b"fmt ",
                       16, 1, 1, rate, rate, 1, 8, b"data", count)


def stereo(corrupt_tail=False):
    fields = struct.pack("<HHIIHHHHI", 0xfffe, 2, 8192, 32768, 4, 16, 22, 12, 3)
    fields += bytes.fromhex("01000000 0000 1000 8000 00aa00389b71")
    data = bytearray()
    for i in range(384):
        left = (0, 1024, 0, -1024)[i % 4]
        right = (0, 0, 512, 0, 0, 0, -512, 0)[i % 8]
        data.extend(struct.pack("<hh", left << 4, (right << 4) | int(corrupt_tail and i == 330)))
    body = b"WAVEfmt " + struct.pack("<I", len(fields)) + fields
    body += b"data" + struct.pack("<I", len(data)) + data
    return b"RIFF" + struct.pack("<I", len(body)) + body


class AudioCliTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="sweepglass audio CLI ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / "input recording.wav"
        self.source.write_bytes(stereo())
        self.audio = self.root / "selected signal.wav"

    def snapshot(self):
        result = {}
        for path in self.root.iterdir():
            state = path.lstat()
            data = (os.readlink(path) if path.is_symlink()
                    else path.read_bytes() if state.st_size <= 1048576 else None)
            result[path.name] = state.st_ino, state.st_size, state.st_mtime_ns, data
        return result

    def invoke(self, *args, source=None, code=0, limit=False):
        before = self.snapshot() if code or "--inspect" in args else None
        cmd = [BINARY, source or self.source, *args]
        if limit:
            if not hasattr(resource, "RLIMIT_FSIZE"):
                self.skipTest("end-crop export needs a child file-size limit")
            cmd = [sys.executable, "-B", "-c", LIMITED_EXEC, *cmd]
        p = subprocess.run(list(map(str, cmd)), cwd=self.root, timeout=12,
                           text=True, capture_output=True)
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

    def check_plan(self, count, *args, fits=True):
        plan = json.loads(self.invoke("--inspect", *args))
        self.assertEqual(plan["selection"]["samples"], count)
        audio = plan["audio"]
        self.assertIs(audio["fits_limits"], fits)
        self.assertEqual((audio["channels"], audio["bits_per_sample"], audio["samples"]),
                         (1, 32, count))
        if fits:
            small = count <= LAST_RIFF
            self.assertEqual(audio["container"], "RIFF" if small else "RF64")
            self.assertEqual(audio["data_bytes"], count * 4)
            self.assertEqual(audio["file_bytes"], count * 4 + (44 if small else 80))
        else:
            for field in ("container", "data_bytes", "file_bytes"):
                self.assertIsNone(audio[field])
        return plan

    def check_small_audio(self, samples, rate):
        self.assertEqual(self.audio.stat().st_size, 44 + 4 * samples)
        with self.audio.open("rb") as stream:
            header = stream.read(44)
        self.assertEqual(struct.unpack("<4sI4s4sIHHIIHH4sI", header),
                         (b"RIFF", 36 + 4 * samples, b"WAVE", b"fmt ", 16, 1, 1,
                          rate, 4 * rate, 4, 32, b"data", 4 * samples))
        with wave.open(str(self.audio), "rb") as source:
            self.assertEqual((source.getnchannels(), source.getsampwidth(), source.getframerate(),
                              source.getnframes(), source.getcomptype()), (1, 4, rate, samples, "NONE"))
            self.assertEqual(len(source.readframes(samples + 1)), samples * 4)
        info = json.loads(self.invoke("--inspect", source=self.audio))["input"]
        self.assertEqual((info["container"], info["channels"], info["bits_per_sample"],
                          info["sample_rate_hz"], info["samples_per_channel"]),
                         ("RIFF", 1, 32, rate, samples))

    def test_small_export_round_trips_including_unanalyzed_tail_and_short_clip(self):
        self.assertIn("--audio", subprocess.check_output([BINARY, "--help"], text=True, timeout=10))
        options = (*GRID, *RANGE, "--channel", "side")
        plan = self.check_plan(335, *options)
        self.assertEqual(plan["stft"]["ignored_tail_samples"], 18)
        summary = self.invoke(*options, "--audio", self.audio)
        self.assertIn(self.audio.name, summary)
        self.assertEqual(set(self.root.iterdir()), {self.audio, self.source})
        self.check_small_audio(335, 8192)
        self.invoke("--audio", "second.wav", "--quiet", source=self.audio)
        self.assertEqual(self.audio.read_bytes(), (self.root / "second.wav").read_bytes())
        self.invoke("--audio", self.audio, "--force", "--quiet", "--end-sample", 1)
        self.check_small_audio(1, 8192)

    def test_byte_rate_limit_applies_only_to_the_audio_export(self):
        self.source.write_bytes(riff_prefix(64, MAX_RATE) + bytes(range(64)))
        self.check_plan(64)
        self.invoke("--audio", self.audio, "--quiet")
        self.check_small_audio(64, MAX_RATE)
        self.source.write_bytes(riff_prefix(64, MAX_RATE + 1) + bytes(range(64)))
        self.check_plan(64, fits=False)
        self.invoke("--features", "valid.csv", "--quiet")
        self.invoke("--audio", self.audio, "--features", "valid.csv", "--quiet", "--force", code=2)
        self.invoke("--audio", "missing.wav", code=2)

    def test_sparse_boundary_plans_then_export_only_a_small_tail(self):
        # RIFF stores file size minus eight, so its final 32-bit PCM payload
        # may bring the file size just beyond 4 GiB. No large export is made.
        total = LAST_RIFF + 2
        prefix = riff_prefix(total, 8192)
        with self.source.open("w+b", buffering=0) as stream:
            stream.seek(1 << 20)
            stream.write(b"\0")
            blocks = getattr(os.fstat(stream.fileno()), "st_blocks", None)
            if blocks is None or blocks * 512 >= 1 << 18:
                self.skipTest("sparse file support unavailable")
            stream.seek(0)
            stream.truncate(0)
            stream.write(prefix)
            try:
                stream.seek(len(prefix) + total - 64)
                stream.write(bytes([192, 128, 64, 128]) * 16)
            except OSError as error:
                if error.errno in (errno.EFBIG, errno.ENOSPC, errno.EINVAL, errno.EOVERFLOW):
                    self.skipTest("filesystem cannot represent the sparse input")
                raise
            self.assertLess(os.fstat(stream.fileno()).st_blocks * 512, 1 << 20)
        for count in (LAST_RIFF - 1, LAST_RIFF, LAST_RIFF + 1, total):
            with self.subTest(samples=count):
                self.check_plan(count, "--end-sample", count)
        tail = ("--start-sample", total - 64, "--end-sample", total)
        self.check_plan(64, *tail)
        self.invoke(*tail, "--audio", self.audio, "--quiet", limit=True)
        self.check_small_audio(64, 8192)
        self.invoke("--fft", 64, "--top", 1, "--peaks", "tail.csv", "--quiet", source=self.audio)
        with (self.root / "tail.csv").open(encoding="ascii", newline="") as stream:
            peak, = csv.DictReader(stream)
        self.assertEqual(float(peak["frequency_hz"]), 2048)
        self.assertAlmostEqual(float(peak["amplitude"]), .5)

    def test_malformed_tail_is_validated_only_when_consumed(self):
        self.source.write_bytes(stereo(corrupt_tail=True))
        self.audio.write_bytes(b"prior clip")
        args = (*GRID, *RANGE, "--channel", "FL", "--quiet")
        # The last complete window ends before sample 330. A spectral-only
        # request succeeds. Audio must also consume and validate the real tail.
        self.invoke(*args, "--spectrum", "prior.csv")
        for peers in ((), ("--png", "new.png", "--spectrum", "prior.csv")):
            with self.subTest(peers=peers):
                diagnostic = self.invoke(*args, "--audio", self.audio, "--force", *peers, code=1)
                self.assertIn("330", diagnostic)
                self.assertIn("channel 2", diagnostic)
        self.invoke("--end-sample", 328, "--audio", self.audio, "--force", "--quiet")
        self.check_small_audio(328, 8192)

    def test_audio_does_not_change_any_peer_and_peers_do_not_filter_audio(self):
        settings = (*GRID, *RANGE, "--channel", "side", "--quiet")
        self.invoke(*settings, "--audio", self.audio)
        audio = self.audio.read_bytes()
        self.audio.unlink()
        paths = {name: self.root / ("output." + name) for name in PEERS}
        flags = [item for name, path in paths.items() for item in ("--" + name, path)]
        options = (*settings, *flags, "--min-hz", 256, "--max-hz", 1536, "--log-frequency",
                   "--columns", 15, "--max-width", 6, "--max-height", 8, "--top", 2,
                   "--overlay-tracks", 1, "--refine", "--event-db", -48, "--mark-events")
        self.invoke(*options)
        expected = {name: path.read_bytes() for name, path in paths.items()}
        for path in paths.values():
            path.unlink()
        self.invoke(*options, "--audio", self.audio)
        self.assertEqual(self.audio.read_bytes(), audio)
        for name, path in paths.items():
            self.assertEqual(path.read_bytes(), expected[name], name)
        self.assertEqual(set(self.root.iterdir()), {self.source, self.audio, *paths.values()})

    def test_usage_and_collision_errors_preserve_prior_exports(self):
        self.audio.write_bytes(b"prior audio")
        for flags in (("--audio",), ("--audio", ""), ("--audio", "--quiet"),
                      ("--audio", "a", "--audio", "b"), ("--inspect", "--audio", "a"),
                      ("--audio", "a", "--inspect"), ("--audio", "a", "--channel", 3),
                      ("--audio", "a", "--columns", 100), ("--audio", "a", "--refine"),
                      ("--audio", "a", "--event-db", -20), ("--audio", "a", "--mark-events")):
            with self.subTest(flags=flags):
                self.invoke(*flags, code=2)
        error = self.invoke("--audio", self.audio, "--features", "new.csv", "--quiet", code=1)
        self.assertIn(self.audio.name, error)
        self.invoke("--audio", self.source, "--png", "out.png", "--force", code=1)
        self.invoke("--audio", "absent/clip.wav", "--peaks", self.audio, "--force", code=1)
        for name in PEERS:
            with self.subTest(output=name):
                self.invoke("--force", "--audio", "same", "--" + name, "./same", code=1)
        original = self.source.read_bytes()
        self.invoke("--force", "--audio", self.audio, "--quiet")
        self.check_small_audio(384, 8192)
        self.assertEqual(self.source.read_bytes(), original)

    def test_hardlink_and_symlink_destinations_with_force(self):
        old = self.root / "prior.csv"
        old.write_bytes(b"earlier results")
        for kind, path in (("hard", old), ("hard", self.source), ("symbolic", self.source),
                           ("symbolic", self.root / "absent")):
            with self.subTest(kind=kind, path=path.name):
                try:
                    if kind == "hard":
                        os.link(path, self.audio)
                    else:
                        self.audio.symlink_to(path.name)
                except (OSError, NotImplementedError) as error:
                    self.skipTest(f"{kind} links unavailable: {error}")
                self.invoke("--force", "--audio", self.audio, "--features", old, code=1)
                self.audio.unlink()


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
