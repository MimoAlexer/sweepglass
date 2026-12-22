"""Mono float WAV plans, CLI isolation, markers and publication safety."""

import errno
import json
import math
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
LIMIT = (1 << 32) - 1
KEY = "float-audio"
FLAG = "--" + KEY
CROP = ("--start-sample", 17, "--end-sample", 5482)
WAVS = ("audio", "band-audio", "aligned-audio")
GRID = ("--fft", 512, "--hop", 256, "--channel", 1, "--max-hz", 3008)
MODES = {
    "onsets": ("--onset-db", -30, "--onset-radius", 0),
    "events": ("--event-db", -20, "--event-gap", 0, "--event-min", 1),
    "notes": ("--note-gap", 1, "--note-min", 2, "--pitch-low", 120,
              "--pitch-high", 600, "--pitch-threshold", .8, "--a4-hz", 440),
}
PEERS = ("png", "plot", "peaks", "tracks", "features", "spectrum", "psd", "pitch",
         "events", "labels", "stereo", "coherence", "channel-stats", "waveform",
         "envelope", "delay", "bands", "band-plot", "flux", "onsets", "onset-labels",
         "harmonics", "notes", "note-labels", "midi", "cues")
ANALYSIS = (*GRID, *MODES["onsets"], *MODES["events"], *MODES["notes"],
            "--fundamental-hz", 220, "--log-frequency",
            "--overlay-tracks", 2, "--phase", "--refine", "--max-width", 10)


def cues(*points):
    entries = b"".join(struct.pack("<II4sIII", key, k, b"data", 0, 0, k) for key, k in points)
    return struct.pack("<4sII", b"cue ", 4 + len(entries), len(points)) + entries


def source_wav(metadata=cues((4, 0), (9, 17), (11, 1024), (72, 5482), (99, 5632))):
    tones = (220, 220, 0, 220, 440, 440, 0, 440, 0, 220, 0)
    pcm = b"".join(struct.pack("<hh", round(16000 * math.sin(math.tau * hz * i / 8192)), 0)
                   for hz in tones for i in range(512))
    fmt = struct.pack("<4sIHHIIHH", b"fmt ", 16, 1, 2, 8192, 32768, 4, 16)
    body = b"WAVE" + fmt + struct.pack("<4sI", b"data", len(pcm)) + pcm + metadata
    return struct.pack("<4sI", b"RIFF", len(body)) + body


def prefix(samples, rate, metadata=b""):
    fmt = struct.pack("<4sIHHIIHH", b"fmt ", 16, 1, 1, rate, rate, 1, 8)
    size = 36 + len(metadata) + samples + samples % 2
    return (struct.pack("<4sI4s", b"RIFF", size, b"WAVE") + fmt + metadata
            + struct.pack("<4sI", b"data", samples))


class FloatAudioCliTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="float audio cli ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "take.wav"
        self.source.write_bytes(source_wav())
        self.room = self.root / "room.wav"
        self.room.write_bytes(source_wav(b""))
        self.result = self.root / "float clip.wav"
        self.noise = ("--noise-file", self.room, "--noise-channel", 1,
                      "--noise-range", "0:4096", "--noise-estimator", "robust",
                      "--noise-factor", .75, "--reduction-db", 24, "--band-gain-db", -6)

    def snapshot(self):
        state = {}
        for path in self.root.iterdir():
            stat = path.lstat()
            data = path.read_bytes() if stat.st_size < (1 << 20) else None
            state[path.name] = stat.st_ino, stat.st_size, stat.st_mtime_ns, data
        return state

    def invoke(self, *args, source=None, code=0):
        before = self.snapshot() if code or "--inspect" in args else None
        cmd = [BINARY, source or self.source, *args]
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

    def plan(self, *args):
        info = json.loads(self.invoke("--inspect", *args))
        expected = dict(info["audio"])
        samples = info["selection"]["samples"]
        expected.update(bits_per_sample=64, encoding="ieee_float")
        points = expected.get("cue_count_upper_bound", expected.get("cue_count", 0))
        extra = (12 + points * 24) if points else 0
        data = samples * 8
        wide = data + 50 + extra > LIMIT
        fits = info["input"]["sample_rate_hz"] * 8 <= LIMIT
        size = data + (94 if wide else 58) + extra
        expected.update(fits_limits=fits, data_bytes=data if fits else None,
                        container=("RF64" if wide else "RIFF") if fits else None)
        field = "file_bytes_upper_bound" if "cue_source" in expected else "file_bytes"
        expected[field] = size if fits else None
        self.assertEqual(info["float_audio"], expected)
        return info["float_audio"]

    def metadata(self, data, samples, rate=8192):
        expected = struct.pack("<4sI4s4sIHHIIHHH4sII4sI", b"RIFF", len(data) - 8, b"WAVE",
                               b"fmt ", 18, 3, 1, rate, 8 * rate, 8, 64, 0,
                               b"fact", 4, samples, b"data", 8 * samples)
        self.assertEqual(data[:58], expected)
        self.assertGreaterEqual(len(data), 58 + samples * 8)
        return data[58 + samples * 8:]

    def test_independent_float_export_and_opt_in_round_trip(self):
        self.assertIn(FLAG, subprocess.check_output([BINARY, "--help"], text=True, timeout=10))
        args = (*CROP, "--channel", 1, "--fft", 256, "--hop", 256)
        summary = self.invoke(*args, FLAG, self.result)
        self.assertIn(self.result.name, summary)
        raw = self.result.read_bytes()
        planned = self.plan(*args)
        self.assertEqual(len(raw), planned["file_bytes"])
        self.assertEqual(self.metadata(raw, 5465), b"")
        self.invoke("--inspect", source=self.result, code=1)
        report = json.loads(self.invoke("--allow-float", "--inspect", source=self.result))
        self.assertEqual(report["input"]["encoding"], "ieee_float")
        self.assertEqual(report["input"]["samples_per_channel"], 5465)
        self.invoke("--allow-float", FLAG, "again.wav", "--quiet", source=self.result)
        self.assertEqual((self.root / "again.wav").read_bytes(), raw)
        one = self.export((KEY,), "--start-sample", 5631)[KEY]
        self.assertEqual(len(one), self.plan("--start-sample", 5631)["file_bytes"])
        self.assertEqual(self.metadata(one, 1), b"")

    def test_all_peer_exports_and_summary_stay_identical(self):
        names = (*PEERS, *WAVS, "noise-profile", "residual-audio")
        self.assertEqual(len(set(names)), 31)
        args = (*ANALYSIS, *CROP, *self.noise, "--copy-cues", "--mark-events",
                "--mark-onsets", "--mark-cues", "--reassign", "--reassign-image")
        old, summary = self.export(names, *args, summary=True)
        new, measured = self.export((*names, KEY), *args, summary=True)
        self.assertEqual(measured, summary)
        for name in old:
            self.assertEqual(new[name], old[name], name)
        simple = (*CROP, "--channel", 1, "--copy-cues")
        self.assertEqual(new[KEY], self.export((KEY,), *simple)[KEY])
        clip = self.plan(*simple)
        self.assertEqual(clip["cue_count"], 3)
        self.assertEqual(len(new[KEY]), clip["file_bytes"])
        self.assertEqual(self.metadata(new[KEY], 5465), cues((9, 0), (11, 1007), (72, 5465)))

    def test_all_detection_modes_embed_the_same_cues_as_pcm(self):
        for mode, controls in MODES.items():
            with self.subTest(detector=mode):
                settings = (*GRID, "--embed-cues", mode, *controls)
                bound = self.plan(*settings)
                self.assertEqual(bound["cue_source"], mode)
                self.assertIsNone(bound["file_bytes"])
                standalone = self.export((KEY,), *settings)[KEY]
                data = self.export((KEY, "audio", mode), *settings)
                self.assertEqual(data[KEY], standalone)
                self.assertLessEqual(len(standalone), bound["file_bytes_upper_bound"])
                count = len(data[mode].splitlines()) - 1
                self.assertGreater(count, 0)
                tail = self.metadata(standalone, 5632)
                self.assertEqual(len(tail), 12 + 24 * count)
                self.assertEqual(tail, data["audio"][44 + 4 * 5632:])
                silent = self.export((KEY,), "--channel", 2, "--embed-cues", mode, *controls)
                self.assertEqual(self.metadata(silent[KEY], 5632), b"")

    def test_sparse_inspection_crosses_rf64_at_each_metadata_boundary(self):
        # RIFF constrains size minus eight, including the mandatory fact
        # chunk and any markers. Never request actual output on this input.
        total = (LIMIT - 50) // 8 + 2
        head = prefix(total, 8192, cues((11, 1)))
        with self.source.open("w+b", buffering=0) as stream:
            stream.seek(1 << 20)
            stream.write(b"\x00")
            blocks = getattr(os.fstat(stream.fileno()), "st_blocks", None)
            if blocks is None or blocks * 512 >= 1 << 18:
                self.skipTest("sparse files unavailable")
            stream.seek(0)
            stream.write(head)
            try:
                stream.truncate(len(head) + total + total % 2)
            except OSError as error:
                if error.errno in (errno.EFBIG, errno.ENOSPC, errno.EINVAL, errno.EOVERFLOW):
                    self.skipTest("filesystem does not support this sparse length")
                raise
            self.assertLess(os.fstat(stream.fileno()).st_blocks * 512, 1 << 20)
        for args, extra in (((), 0), (("--copy-cues",), 36),
                            (("--embed-cues", "events"), 12 + 65536 * 24)):
            last = (LIMIT - 50 - extra) // 8
            for count, mode in ((last, "RIFF"), (last + 1, "RF64")):
                with self.subTest(metadata=args, samples=count):
                    plan = self.plan("--fft", 256, "--hop", 256, "--end-sample", count, *args)
                    self.assertEqual(plan["container"], mode)

    def test_float_byte_rate_limit_does_not_apply_to_pcm32(self):
        highest = LIMIT // 8
        self.source.write_bytes(prefix(256, highest) + bytes(range(256)))
        self.assertTrue(self.plan()["fits_limits"])
        self.invoke(FLAG, self.result, "--quiet")
        self.assertEqual(self.metadata(self.result.read_bytes(), 256, highest), b"")
        self.source.write_bytes(prefix(256, highest + 1) + bytes(range(256)))
        self.assertFalse(self.plan()["fits_limits"])
        self.invoke("--audio", "pcm.wav", "--quiet")
        self.invoke(FLAG, self.result, "--audio", "pcm.wav", "--force", "--summary", code=2)

    def test_invalid_controls_and_file_collisions(self):
        self.result.write_bytes(b"existing WAV")
        for args in (
            (FLAG,), (FLAG, ""), (FLAG, "one", FLAG, "two"), ("--inspect", FLAG, "a"),
            (FLAG, "a", "--band-gain-db", -3), (FLAG, "a", "--lag-samples", 1),
            (FLAG, "a", "--noise-file", self.room), (FLAG, "a", "--noise-range", "0:4096"),
            (FLAG, "a", "--copy-cues", "--embed-cues", "notes"),
        ):
            with self.subTest(options=args):
                self.invoke(*args, code=2)
        self.invoke(FLAG, self.result, "--audio", "new.wav", code=1)
        self.invoke(FLAG, self.source, "--force", "--summary", code=1)
        self.invoke(*GRID, *self.noise, FLAG, self.room, "--band-audio", self.result, "--force", code=1)
        for name in (*WAVS, "residual-audio", "peaks"):
            self.invoke(FLAG, self.result, "--" + name, "./" + self.result.name, "--force", code=1)
        self.invoke(FLAG, self.result, "--force", "--audio", "missing/new.wav", code=1)
        try:
            os.link(self.source, self.root / "alias.wav")
        except (OSError, NotImplementedError) as error:
            self.skipTest(f"hard links unavailable: {error}")
        self.invoke(FLAG, "alias.wav", "--force", code=1)

    def test_invalid_last_float_sample_aborts_the_whole_export(self):
        self.invoke(FLAG, self.result, "--quiet")
        data = bytearray(self.result.read_bytes())
        struct.pack_into("<Q", data, len(data) - 8, 0x7ff0000000000001)
        self.result.write_bytes(data)
        args = ("--allow-float", "--fft", 256, "--hop", 95, "--features", "prior.csv")
        self.invoke(*args, "--quiet", source=self.result)
        error = self.invoke(*args, FLAG, "out.wav", "--summary", "--force", source=self.result, code=1)
        self.assertIn("sample 5631", error)
        self.assertIn("channel 1", error)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
