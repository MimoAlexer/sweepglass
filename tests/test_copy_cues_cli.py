"""Copy-cue planning, CLI safety and reinspection of exported audio."""

import copy
import errno
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
OUTPUTS = ("audio", "band-audio", "aligned-audio")
GRID = ("--fft", 128, "--hop", 43)
CROP = ("--start-cue", 1, "--end-cue", 8)
POSITIONS = (0, 16, 17, 19, 24, 24, 96, 296, 304, 320)
LIMIT = (1 << 32) - 1


def chunk(tag, data):
    return struct.pack("<4sI", tag, len(data)) + data + b"\0" * (len(data) % 2)


def cues(offsets):
    entries = b"".join(struct.pack("<II4sIII", i, k, b"data", 0, 0, k)
                       for i, k in enumerate(offsets))
    return chunk(b"cue ", struct.pack("<I", len(offsets)) + entries)


def recording(metadata=cues(POSITIONS), channels=2):
    fmt = struct.pack("<HHIIHH", 1, channels, 8192, 8192 * channels, channels, 8)
    data = bytes((i * 19) % 256 for i in range(320 * channels))
    body = b"WAVE" + chunk(b"fmt ", fmt) + chunk(b"data", data) + metadata
    return struct.pack("<4sI", b"RIFF", len(body)) + body


class CopyCuesCliTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="sg copy markers ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "field recording.wav"
        self.source.write_bytes(recording())

    def snapshot(self):
        state = {}
        for path in self.root.iterdir():
            stat = path.stat()
            data = path.read_bytes() if stat.st_size <= 1048576 else None
            state[path.name] = stat.st_ino, stat.st_size, stat.st_mtime_ns, data
        return state

    def invoke(self, *args, source=None, code=0):
        before = self.snapshot() if code or "--inspect" in args else None
        cmd = [BINARY, source or self.source, *GRID, *args]
        p = subprocess.run(list(map(str, cmd)), cwd=self.root, capture_output=True,
                           text=True, timeout=12)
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

    def check_plan(self, *args, positions=POSITIONS, lag=0):
        plan = json.loads(self.invoke("--inspect", *args))
        copied = json.loads(self.invoke("--copy-cues", *args, "--inspect"))
        expected = copy.deepcopy(plan)
        start = plan["selection"]["start_sample"]
        stop = plan["selection"]["end_sample_exclusive"]
        for name, channels in (("audio", 1), ("float_audio", 1), ("aligned_audio", 2)):
            audio = expected[name]
            if audio is None:
                continue
            self.assertNotIn("cue_count", audio)
            shift = lag if channels == 2 else 0
            left = start + max(0, -shift)
            samples = stop - start - abs(shift)
            n = sum(left <= k <= left + samples for k in positions)
            extra = 12 + 24 * n if n else 0
            floating = name == "float_audio"
            size = samples * channels * (8 if floating else 4)
            header = 58 if floating else 44
            wide = header - 8 + size + extra > LIMIT
            audio.update(cue_count=n, samples=samples, data_bytes=size,
                         container="RF64" if wide else "RIFF",
                         file_bytes=header + (36 if wide else 0) + size + extra)
        self.assertEqual(copied, expected)
        return copied

    def check_file(self, path, audio):
        self.assertEqual(path.stat().st_size, audio["file_bytes"])
        info = json.loads(self.invoke("--inspect", source=path))["input"]
        self.assertEqual(info["samples_per_channel"], audio["samples"])
        self.assertEqual(info["cue_count"], audio["cue_count"])

    def test_each_audio_export_accepts_the_flag_and_keeps_closed_boundaries(self):
        help_text = subprocess.check_output([BINARY, "--help"], text=True, timeout=10)
        self.assertIn("--copy-cues", help_text)
        for kind in OUTPUTS:
            with self.subTest(output=kind):
                args = (*CROP, "--lag-samples", -8) if kind == "aligned-audio" else CROP
                copied = self.check_plan(*args, lag=-8 if kind == "aligned-audio" else 0)
                audio = copied["aligned_audio" if kind == "aligned-audio" else "audio"]
                path = self.root / (kind + ".wav")
                self.invoke(*args, "--" + kind, path, "--copy-cues", "--quiet")
                self.check_file(path, audio)
        self.source.write_bytes(recording(channels=1))
        mono = self.check_plan()
        self.assertIsNone(mono["aligned_audio"])
        self.invoke("--audio", "mono.wav", "--copy-cues", "--quiet")
        self.check_file(self.root / "mono.wav", mono["audio"])

    def test_aligned_counts_follow_the_left_timeline_only(self):
        paths = {name: self.root / (name + ".wav") for name in OUTPUTS}
        flags = [item for name, path in paths.items() for item in ("--" + name, path)]
        for lag in (0, 8, -8, 287, -287):
            with self.subTest(lag=lag):
                args = (*CROP, "--pair", "2,1", "--channel", "side", "--lag-samples", lag)
                plan = self.check_plan(*args, lag=lag)
                self.assertEqual(plan["audio"]["cue_count"], 8)
                self.invoke(*args, *flags, "--cues", "selected.csv", "--copy-cues", "--force", "--quiet")
                for name, path in paths.items():
                    self.check_file(path, plan["aligned_audio" if name == "aligned-audio" else "audio"])
                self.assertEqual(len((self.root / "selected.csv").read_bytes().splitlines()), 9)

    def test_no_markers_no_chunk_or_size_change(self):
        for metadata, args in ((b"", ()), (cues(()), ()),
                               (cues(POSITIONS), ("--start-sample", 25, "--end-sample", 95))):
            self.source.write_bytes(recording(metadata))
            plan = self.check_plan(*args, positions=())
            for name in OUTPUTS:
                path = self.root / (name + ".wav")
                flags = (*args, "--" + name, path, "--quiet", "--force")
                self.invoke(*flags)
                original = path.read_bytes()
                self.invoke("--copy-cues", *flags)
                self.assertEqual(path.read_bytes(), original)
                self.check_file(path, plan["aligned_audio" if name == "aligned-audio" else "audio"])

    def test_usage_and_path_failures_preserve_files(self):
        target = self.root / "prior.wav"
        target.write_bytes(b"previous result")
        for flags in ((), ("--cues", "a"), ("--midi", "a"), ("--plot", "a"),
                      ("--inspect", "--audio", "a"), ("--copy-cues", "--audio", "a"),
                      ("--aligned-audio", "a", "--lag-samples", 320)):
            with self.subTest(flags=flags):
                self.invoke("--copy-cues", *flags, code=2)
        self.invoke("--copy-cues", "--audio", target, "--cues", "new", code=1)
        self.invoke("--force", "--copy-cues", "--aligned-audio", self.source, "--audio", target, code=1)
        self.invoke("--force", "--copy-cues", "--band-audio", "same", "--cues", "./same", code=1)
        self.invoke("--force", "--copy-cues", "--band-audio", target, "--audio", "missing/new", code=1)

    def test_corrupt_markers_fail_only_when_requested(self):
        prior = self.root / "prior.csv"
        prior.write_bytes(b"previous table")
        for broken in (cues((321,)), cues(()) + cues((3,)), chunk(b"cue ", struct.pack("<I", 1))):
            self.source.write_bytes(recording(broken))
            for name in OUTPUTS:
                with self.subTest(kind=name, metadata=broken):
                    path = self.root / "plain.wav"
                    flags = ("--" + name, path, "--force", "--quiet")
                    self.invoke(*flags)
                    info = json.loads(self.invoke("--inspect", source=path))["input"]
                    self.assertEqual(info["cue_count"], 0)
                    error = self.invoke(*flags, "--features", prior, "--copy-cues", code=1)
                    self.assertIn("cue", error.lower())

    def test_one_cue_can_change_either_plan_to_rf64(self):
        # One sparse stereo PCM8 source, inspected only. All metadata is
        # before the hole and no command here contains an output option.
        count = (LIMIT - 36) // 4
        fmt = struct.pack("<HHIIHH", 1, 2, 8192, 16384, 2, 8)
        body = chunk(b"fmt ", fmt) + cues((0,)) + struct.pack("<4sI", b"data", LIMIT)
        ds64 = struct.pack("<QQQI", 40 + len(body) + count * 2, count * 2, count, 0)
        prefix = struct.pack("<4sI4s", b"RF64", LIMIT, b"WAVE") + chunk(b"ds64", ds64) + body
        with self.source.open("w+b", buffering=0) as stream:
            stream.seek(1 << 20)
            stream.write(b"\0")
            blocks = getattr(os.fstat(stream.fileno()), "st_blocks", None)
            if blocks is None or blocks * 512 >= 1 << 18:
                self.skipTest("sparse files unavailable")
            stream.seek(0)
            stream.truncate(0)
            stream.write(prefix)
            try:
                stream.seek(len(prefix) + count * 2 - 1)
                stream.write(b"\0")
            except OSError as error:
                if error.errno in (errno.EFBIG, errno.ENOSPC, errno.EOVERFLOW, errno.EINVAL):
                    self.skipTest("filesystem cannot hold sparse fixture")
                raise
            self.assertLess(os.fstat(stream.fileno()).st_blocks * 512, 1 << 20)
        for name, stride in (("audio", 4), ("float_audio", 8), ("aligned_audio", 8)):
            last = (LIMIT - (50 if name == "float_audio" else 36) - 36) // stride
            for end, expected in ((last, "RIFF"), (last + 1, "RF64")):
                with self.subTest(kind=name, samples=end):
                    args = ("--end-sample", end)
                    plain = json.loads(self.invoke("--inspect", *args))
                    self.assertEqual(plain["input"]["container"], "RF64")
                    self.assertEqual(plain[name]["container"], "RIFF")
                    plan = self.check_plan(*args, positions=(0,))
                    self.assertEqual(plan[name]["container"], expected)
        # Same number of stored stereo frames, but only one lag sign keeps
        # the marker at source sample zero on the left channel's timeline.
        for lag, expected in ((-1, "RIFF"), (1, "RF64")):
            end = (LIMIT - 72) // 8 + 2
            plan = self.check_plan("--end-sample", end, "--lag-samples", lag,
                                   positions=(0,), lag=lag)
            self.assertEqual(plan["aligned_audio"]["container"], expected)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
