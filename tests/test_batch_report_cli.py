"""Atomic batch-report destinations and byte-preserving filename diagnostics."""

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
REPORT = "--batch-report"
TABLE = ("--cues", "out/{name}.csv")


def recording(cycles=40):
    fmt = struct.pack("<4sIHHIIHH", b"fmt ", 16, 1, 1, 8000, 16000, 2, 16)
    samples = struct.pack("<4h", 1000, 0, -1000, 0) * cycles
    body = b"WAVE" + fmt + struct.pack("<4sI", b"data", len(samples)) + samples
    return b"RIFF" + struct.pack("<I", len(body)) + body


WAVE = recording()


def unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate key in batch report")
    return result


def display(raw):
    # One substitution per bad byte, including a truncated multibyte prefix.
    text = raw.decode("utf-8", "surrogateescape")
    return "".join("\ufffd" if 0xdc80 <= ord(c) <= 0xdcff else c for c in text)


class BatchReportCliTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="batch report checks ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.input = self.root / "input"
        self.out = self.root / "out"
        self.input.mkdir()
        self.out.mkdir()
        self.report = self.root / "batch run.json"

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

    def invoke(self, *args, code=0, protected=False, prefix=()):
        before = self.snapshot() if protected else None
        cmd = [str(token) for token in (*prefix, BINARY, *args)]
        p = subprocess.run(cmd, cwd=self.root, capture_output=True, timeout=30)
        if prefix and p.returncode == 77:
            self.skipTest("host does not support a child file-size limit")
        self.assertEqual(p.returncode, code, f"{cmd!r}\n{p.stdout[:500]!r}\n{p.stderr[:500]!r}")
        if protected:
            self.assertEqual(self.snapshot(), before, args)
        if "--quiet" in args:
            self.assertEqual(p.stdout, b"")
        if code in (1, 2):
            self.assertTrue(p.stderr.strip(), args)
        elif code == 0:
            self.assertEqual(p.stderr, b"")
        return p.stdout, p.stderr

    def read_report(self, statuses, code=0):
        data = json.loads(self.report.read_bytes().decode("utf-8"), object_pairs_hook=unique)
        self.assertEqual(set(data), {"version", "files", "counts", "exit_code"})
        self.assertTrue(data["version"])
        self.assertEqual(data["exit_code"], code)
        self.assertEqual(len(data["files"]), len(statuses))
        self.assertEqual(data["counts"], dict(total=len(statuses),
                         ok=sum(v == 0 for v in statuses.values()),
                         failed=sum(v in (1, 2) for v in statuses.values()),
                         over_tolerance=0, skipped=0))
        for index, (name, row) in enumerate(zip(sorted(statuses), data["files"]), 1):
            fields = {"index", "name", "status", "exit_code", "error"}
            self.assertEqual(row["index"], index)
            self.assertEqual(row["name"], display(name))
            if display(name).encode("utf-8") != name:
                fields.add("name_hex")
                self.assertEqual(row["name_hex"], name.hex())
            self.assertEqual(set(row), fields)
            self.assertEqual(row["exit_code"], statuses[name])
            self.assertEqual(row["status"], ("ok", "error", "usage")[statuses[name]])
            if statuses[name]:
                self.assertIsInstance(row["error"], str)
                self.assertTrue(row["error"].strip())
            else:
                self.assertIsNone(row["error"])
        return data

    def test_usage_and_empty_directory_leave_no_report(self):
        page, _ = self.invoke("--help", REPORT, protected=True)
        self.assertIn(REPORT.encode(), page)
        self.invoke(*BATCH, *TABLE, REPORT, self.report, "--quiet", code=1, protected=True)
        source = self.add("one.wav")
        for args in ((source, "--features", "standalone.csv", REPORT, self.report),
                     (*BATCH, REPORT, self.report), (*BATCH, *TABLE, REPORT),
                     (*BATCH, *TABLE, REPORT, self.report, REPORT, "other.json"),
                     (*BATCH, *TABLE, REPORT, self.report, "--summary"),
                     (*BATCH, REPORT, self.report, "--inspect")):
            with self.subTest(flags=args):
                self.invoke(*args, code=2, protected=True)
        for bad in ("out/{name}.json", "out/{stem}.json", "out/{unknown}.json",
                    "out/{stem}/report.json", "out/bad{.json", "out/}.json"):
            with self.subTest(report=bad):
                self.invoke(*BATCH, *TABLE, REPORT, bad, code=2, protected=True)

    @unittest.skipUnless(os.name == "posix", "POSIX byte names required")
    def test_control_bytes_quotes_unicode_and_diagnostics(self):
        names = {b'A.\x01\x07\x1b\t\n\r"\\\x7f.wav': 0,
                 "Z.\u2603.\U0001f3b5.WAVE".encode("utf-8"): 0,
                 "bad.\u0085\u2028\u2029.\x07.wav".encode("utf-8"): 1,
                 b"literal-{stem}.wav": 0, b"short-\tclip.wav": 2}
        cases = {0: WAVE, 1: b"not audio", 2: recording(2)}
        for name, code in names.items():
            self.add(os.fsdecode(name), cases[code])
        out, err = self.invoke(*BATCH, *TABLE, REPORT, self.report, "--start-sample", 16, code=1)
        self.read_report(names, 1)
        for text in (out, err, self.report.read_bytes()):
            text.decode("utf-8")
            for bad in (b"\x01", b"\x07", b"\x1b", b"\r", b"\x7f"):
                self.assertNotIn(bad, text)
        self.assertEqual({os.fsencode(p.name) for p in self.out.iterdir()},
                         {key + b".csv" for key, status in names.items() if not status})

    @unittest.skipUnless(os.name == "posix", "POSIX byte names required")
    def test_distinct_invalid_sequences_preserve_the_original_basename(self):
        # Three distinct filenames render as the same text. A genuine U+FFFD
        # is valid UTF-8 and must not receive an extra name_hex field.
        names = {b"raw-\xef\xbf\xbd.wav": 0, b"raw-\x80.wav": 0, b"raw-\xff.wav": 0,
                 b"bad-\xe2\x82.wav": 1, b"overlong-\xc0\xaf.wav": 0,
                 b"\xf0\x80\x80A-\xe2\x98\x83.wav": 0}
        try:
            for raw, code in names.items():
                self.add(os.fsdecode(raw), WAVE if not code else b"invalid WAV")
        except (UnicodeError, OSError) as error:
            self.skipTest("host filesystem rejects raw filenames: " + str(error))
        if {os.fsencode(p.name) for p in self.input.iterdir()} != set(names):
            self.skipTest("host filesystem normalizes raw filenames")
        _, error = self.invoke(*BATCH, REPORT, self.report, *TABLE, "--quiet", code=1)
        error.decode("utf-8")
        self.read_report(names, 1)
        self.assertEqual({os.fsencode(p.name) for p in self.out.iterdir()},
                         {key + b".csv" for key, status in names.items() if not status})

    def test_direct_aliases_inputs_fixed_paths_and_late_output(self):
        self.add("A.wav")
        last = self.add("Z.wav")
        fixed = self.root / "fixed.wav"
        fixed.write_bytes(WAVE)
        for path, extra in ((last, ()), ("out/./Z.wav.csv", ()), ("missing/report.json", ()),
                            (self.out, ()), (fixed, ("--reference", fixed, "--check-error", 0)),
                            (fixed, ("--noise-file", fixed, "--noise-profile", "out/{stem}.noise"))):
            with self.subTest(path=path, extra=extra):
                self.invoke(*BATCH, "--fft", 64, *TABLE, *extra, REPORT, path,
                            "--force", "--quiet", code=1, protected=True)

    def test_force_replaces_only_a_valid_report_after_successful_preflight(self):
        self.add("A.wav")
        self.add("Z.wav")
        self.report.write_bytes(b"old report\n" * 512)
        flags = (*BATCH, *TABLE, REPORT, self.report)
        self.invoke(*flags, code=1, protected=True)
        self.invoke(*flags, "--features", "out/{name}.csv", "--force", code=1, protected=True)
        self.invoke(*flags, "--force", "--quiet")
        self.read_report({b"A.wav": 0, b"Z.wav": 0})
        self.assertEqual({p.name for p in self.out.iterdir()}, {"A.wav.csv", "Z.wav.csv"})
        self.assertEqual({p.name for p in self.root.iterdir()}, {"input", "out", self.report.name})
        # The reciprocal conflict must not leave a new batch report behind.
        self.invoke(*BATCH, *TABLE, REPORT, "fresh.json", code=1, protected=True)

    def test_source_reference_and_peer_hardlinks_even_with_force(self):
        self.add("A.wav")
        last = self.add("Z.wav")
        fixed = self.root / "reference.wav"
        fixed.write_bytes(WAVE)
        peer = self.out / "Z.wav.csv"
        peer.write_bytes(b"old table")
        aliases = [(last, "recording.json", ()), (peer, "table.json", ()),
                   (fixed, "reference.json", ("--reference", fixed, "--check-error", 0)),
                   (fixed, "noise.json", ("--noise-file", fixed, "--noise-profile", "out/{name}.noise"))]
        try:
            for path, alias, _ in aliases:
                os.link(path, self.root / alias)
        except (OSError, NotImplementedError) as error:
            self.skipTest(str(error))
        for _, alias, flags in aliases:
            with self.subTest(alias=alias):
                self.invoke(*BATCH, "--fft", 64, *TABLE, *flags, REPORT, alias, "--force",
                            code=1, protected=True)
        # Replacing an unrelated hardlink may never rewrite its other name.
        os.link(fixed, self.report)
        self.invoke(*BATCH, *TABLE, REPORT, self.report, "--force", "--quiet")
        self.assertEqual(fixed.read_bytes(), WAVE)
        self.read_report({b"A.wav": 0, b"Z.wav": 0})

    def test_symlinked_parent_collision_and_forced_symlink_destinations(self):
        self.add("A.wav")
        source = self.add("Z.wav")
        try:
            (self.root / "alias").symlink_to(self.out, target_is_directory=True)
            self.report.symlink_to(source)
            (self.root / "dangling.json").symlink_to(self.root / "absent")
        except (OSError, NotImplementedError) as error:
            self.skipTest(str(error))
        for target in ("alias/Z.wav.csv", self.report, "dangling.json"):
            self.invoke(*BATCH, *TABLE, REPORT, target, "--force", code=1, protected=True)

    @unittest.skipUnless(hasattr(resource, "RLIMIT_FSIZE") and hasattr(signal, "SIGXFSZ"),
                         "requires a POSIX child file-size limit")
    def test_failed_report_write_preserves_prior_report_and_published_tables(self):
        # Restrict only this CLI child. Header-only tables fit, the JSON does not.
        self.add("A.wav")
        self.add("Z.wav")
        self.report = self.root / "bell\x07.json"
        self.report.write_bytes(b"old report")
        before = self.report.stat().st_ino
        launcher = """
import os, resource, signal, sys
try:
    signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
    resource.setrlimit(resource.RLIMIT_FSIZE, (128, 128))
except (ValueError, OSError):
    sys.exit(77)
os.execv(sys.argv[1], sys.argv[1:])
"""
        out, err = self.invoke(*BATCH, *TABLE, REPORT, self.report, "--force", "--quiet", code=1,
                               prefix=(sys.executable, "-B", "-c", launcher))
        self.assertNotIn(b"\x07", out + err)
        self.assertEqual(self.report.read_bytes(), b"old report")
        self.assertEqual(self.report.stat().st_ino, before)
        self.assertEqual({p.name for p in self.root.iterdir()}, {"input", "out", self.report.name})
        self.assertEqual({p.name for p in self.out.iterdir()}, {"A.wav.csv", "Z.wav.csv"})
        for table in self.out.iterdir():
            self.assertTrue(table.read_bytes().startswith(b"cue_id,sample,"))


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
