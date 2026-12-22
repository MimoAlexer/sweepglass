"""Read-only batch JSON, failed and skipped records, and stdout failures."""

import json
import os
from pathlib import Path
import signal
import struct
import subprocess
import sys
import tempfile
import unittest

try:
    import resource
except ImportError:
    resource = None


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
BATCH = ("--batch", "input")
MODES = {"--inspect": "plan", "--summary": "summary"}


def recording(cycles=40):
    fmt = struct.pack("<4sIHHIIHH", b"fmt ", 16, 1, 1, 8000, 16000, 2, 16)
    samples = struct.pack("<4h", 1000, 0, -1000, 0) * cycles
    body = b"WAVE" + fmt + struct.pack("<4sI", b"data", len(samples)) + samples
    return b"RIFF" + struct.pack("<I", len(body)) + body


WAVE = recording()


def float_tail():
    fmt = struct.pack("<4sIHHIIHH", b"fmt ", 16, 3, 1, 8000, 32000, 4, 32)
    samples = struct.pack("<f", .5) * 156 + struct.pack("<I", 0x7fc00000)
    body = b"WAVE" + fmt + struct.pack("<4sI", b"data", len(samples)) + samples
    return b"RIFF" + struct.pack("<I", len(body)) + body


def unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate key in batch report")
    return result


def display(raw):
    # One substitution per bad byte, including a truncated multibyte prefix.
    text = raw.decode("utf-8", "surrogateescape")
    return "".join("\ufffd" if 0xdc80 <= ord(c) <= 0xdcff else c for c in text)


class BatchStdoutCliTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="batch stdout checks ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.input = self.root / "input"
        self.out = self.root / "out"
        self.input.mkdir()
        self.out.mkdir()
        (self.out / "previous.json").write_bytes(b"previous report")

    def add(self, name, data=None):
        source = self.input / name
        source.write_bytes(WAVE if data is None else data)
        return source

    def snapshot(self):
        def info(path):
            stat = path.lstat()
            if path.is_symlink():
                payload = os.readlink(path)
            else:
                payload = None if path.is_dir() else path.read_bytes()
            return stat.st_ino, stat.st_mtime_ns, payload
        return {p.relative_to(self.root): info(p) for p in self.root.rglob("*")}

    def invoke(self, *args, code=0, reject=False, prefix=(), stream=subprocess.PIPE):
        before = self.snapshot()
        cmd = [str(token) for token in (*prefix, BINARY, *args)]
        p = subprocess.run(cmd, cwd=self.root, stdout=stream, stderr=subprocess.PIPE, timeout=20)
        self.assertEqual(self.snapshot(), before, args)
        if prefix and p.returncode == 77:
            self.skipTest("host does not support a child file-size limit")
        self.assertEqual(p.returncode, code, f"{cmd!r}\n{p.stderr[:500]!r}")
        if reject:
            self.assertFalse(p.stdout)
            self.assertTrue(p.stderr.strip())
            return
        if code == 0:
            self.assertEqual(p.stderr, b"")
        for raw in (p.stdout, p.stderr):
            self.assertNotIn(b"\x07", raw)
            self.assertNotIn(b"\x1b", raw)
            raw.decode("utf-8")
        return json.loads(p.stdout.decode("utf-8"), object_pairs_hook=unique)

    def check_report(self, mode, expected, code, *args, stop=False):
        policy = ("--fail-fast",) if stop else ()
        report = self.invoke(*BATCH, mode, *policy, *args, code=code)
        self.assertEqual(report["exit_code"], code)
        self.assertTrue(report["version"])
        statuses = list(expected.values())
        self.assertEqual(report["counts"], dict(total=len(expected), ok=statuses.count(0),
                         failed=statuses.count(1) + statuses.count(2),
                         skipped=statuses.count(None), over_tolerance=0))
        self.assertEqual(len(report["files"]), len(expected))
        field = MODES[mode]
        other = "summary" if field == "plan" else "plan"
        for index, (name, row) in enumerate(zip(sorted(expected), report["files"]), 1):
            status = expected[name]
            self.assertEqual(row["index"], index)
            self.assertEqual(row["name"], display(name))
            if display(name).encode("utf-8") != name:
                self.assertEqual(row["name_hex"], name.hex())
            else:
                self.assertNotIn("name_hex", row)
            self.assertEqual(row["status"], {0: "ok", 1: "error", 2: "usage", None: "skipped"}[status])
            self.assertEqual(row["exit_code"], status)
            self.assertNotIn(other, row)
            if status in (1, 2):
                self.assertIsInstance(row["error"], str)
                self.assertTrue(row["error"].strip())
            else:
                self.assertIsNone(row["error"])
            if status == 0:
                single = self.invoke(self.input / os.fsdecode(name), mode, *args)
                self.assertEqual(row[field], single, name)
            else:
                self.assertIsNone(row[field])
        return report["files"]

    def test_default_continuation_and_fail_fast_in_source_byte_order(self):
        self.add("a last.WAV")
        self.add("Z.short.wav", recording(2))
        self.add("A two.wave")
        self.add("B.bad.wav", b"not a WAVE stream")
        (self.input / "ignore.txt").write_bytes(b"ignore")
        expected = {b"A two.wave": 0, b"B.bad.wav": 1, b"Z.short.wav": 2, b"a last.WAV": 0}
        stopped = {**expected, b"Z.short.wav": None, b"a last.WAV": None}
        args = ("--start-sample", 17, "--window-ms", 10, "--hop-ms", "2.5", "--fft", "auto")
        for mode in MODES:
            with self.subTest(mode=mode):
                self.check_report(mode, expected, 1, *args)
                self.check_report(mode, stopped, 1, *args, stop=True)

    def test_header_only_inspection_and_invalid_sample_in_ignored_tail(self):
        self.add("valid.wav")
        self.add("tail.wav", float_tail())
        args = ("--allow-float", "--window", 64, "--fft", 128, "--hop", 64)
        plans = self.check_report("--inspect", {b"tail.wav": 0, b"valid.wav": 0}, 0, *args)
        self.assertEqual(plans[0]["plan"]["stft"]["ignored_tail_samples"], 29)
        rows = self.check_report("--summary", {b"tail.wav": 1, b"valid.wav": 0}, 1, *args)
        self.assertIn("156", rows[0]["error"])

    @unittest.skipUnless(os.name == "posix", "POSIX byte names required")
    def test_control_bytes_and_literal_filename_tokens_in_json_only_stdout(self):
        expected = {b'line\n\x07\x1b"\\file.wav': 0, b"literal-{name}.wave": 0,
                    b"bad-\t\x07\x1b.wav": 1}
        for raw, code in expected.items():
            self.add(os.fsdecode(raw), WAVE if code == 0 else b"bad header")
        for mode in MODES:
            self.check_report(mode, expected, 1)

    @unittest.skipUnless(os.name == "posix", "POSIX byte names required")
    def test_original_bytes_survive_identical_display_names(self):
        expected = {b"raw-\xff.wav": 0, b"raw-\x80.wav": 0, b"raw-\xef\xbf\xbd.wav": 0,
                    b"truncated-\xe2\x82.wav": 0}
        try:
            for name in expected:
                self.add(os.fsdecode(name))
        except (OSError, UnicodeError) as error:
            self.skipTest("filesystem rejects raw byte names: " + str(error))
        if {os.fsencode(p.name) for p in self.input.iterdir()} != set(expected):
            self.skipTest("filesystem normalizes raw filenames")
        for mode in MODES:
            self.check_report(mode, expected, 0)

    def test_invalid_modes_and_exports_produce_no_partial_stdout(self):
        self.add("one.wav")
        for mode in MODES:
            for params in (("--quiet",), ("--force",), (mode,), ("--batch-report", "report.json"),
                           ("--batch-report", "out/previous.json"), ("--summary-file", "out/{name}.json"),
                           ("--features", "out/{stem}.csv"), ("--audio", "out/{name}"),
                           ("--plot", "out/{name}.svg"), ("--npz", "out/{stem}.npz"),
                           ("--fail-fast", "--png", "out/{stem}.png"), ("--fft", "auto")):
                with self.subTest(mode=mode, params=params):
                    self.invoke(*BATCH, mode, *params, code=2, reject=True)
        self.invoke(*BATCH, "--summary", "--inspect", code=2, reject=True)

    def test_no_preflight_output_but_complete_json_when_every_recording_fails(self):
        self.add("ignored.txt")
        for mode in MODES:
            for path in ("missing", "input", "out/previous.json"):
                self.invoke("--batch", path, mode, code=1, reject=True)
        self.add("empty.wav", b"")
        self.add("broken.wav", b"no header")
        for mode in MODES:
            self.check_report(mode, {b"empty.wav": 1, b"broken.wav": 1}, 1)

    @unittest.skipUnless(hasattr(resource, "RLIMIT_FSIZE") and hasattr(signal, "SIGXFSZ"),
                         "requires a POSIX child file-size limit")
    def test_unwritable_stdout_cannot_return_success(self):
        # A zero-byte limit in the child simulates a full output device.
        self.add("one.wav")
        launcher = """
import os, resource, signal, sys
try:
    signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
    resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))
except (ValueError, OSError):
    sys.exit(77)
os.execv(sys.argv[1], sys.argv[1:])
"""
        for mode in MODES:
            with self.subTest(mode=mode), (self.out / "stream").open("wb") as stream:
                self.invoke(*BATCH, mode, code=1, reject=True, stream=stream,
                            prefix=(sys.executable, "-B", "-c", launcher))
                self.assertEqual(stream.tell(), 0)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
