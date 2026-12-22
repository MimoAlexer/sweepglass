"""Check the batch JSON against fresh single-file invocations and their artifacts."""

import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
STATUS = {0: "ok", 1: "error", 2: "usage", 3: "over_tolerance", None: "skipped"}


def recording(change=0, size=142):
    """Only sample 11 differs. The tolerance is exactly 512 PCM16 steps."""
    data = [((i * 83) % 4096) - 2048 for i in range(size)]
    if change:
        data[11] += change
    body = struct.pack(f"<{size}h", *data)
    fmt = struct.pack("<HHIIHH", 1, 1, 8000, 16000, 2, 16)
    return (b"RIFF" + struct.pack("<I", 36 + len(body)) + b"WAVEfmt \x10\0\0\0"
            + fmt + b"data" + struct.pack("<I", len(body)) + body)


GOOD = (b"01 matching.wav", recording(), 0)
OVER = (b"02 above.WAVE", recording(-513), 3)
USAGE = (b"3 tiny.wav", recording(size=4), 2)
BAD = (b"A broken.Rf64", b"not a wave", 1)
LIMIT = (b"b equal.wav", recording(512), 0)


def unique_keys(items):
    obj = dict(items)
    if len(obj) != len(items):
        raise ValueError("Duplicate batch-report key")
    return obj


class BatchReportTests(unittest.TestCase):
    def verify(self, cases, *, stop=False, quiet=False, exports=True):
        temp = tempfile.TemporaryDirectory(prefix="sweepglass batch report ")
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        for name in ("in", "actual", "single"):
            (root / name).mkdir()
        (root / "control.wav").write_bytes(recording())
        (root / "in" / "skip.wav.backup").write_bytes(b"ignored")
        ordered = sorted(cases, key=lambda row: row[0])
        for raw, contents, _ in reversed(ordered):
            (root / "in" / os.fsdecode(raw)).write_bytes(contents)

        def run(*args):
            proc = subprocess.run(list(map(str, [BINARY, *args])), capture_output=True,
                                  cwd=root, timeout=20)
            self.assertIn(proc.returncode, range(4), (proc.args, proc.stderr))
            return proc

        flags = ["--reference", "control.wav", "--check-error", "0.015625",
                 "--start-sample", 7, "--fft", "auto", "--window-ms", "4",
                 "--hop-ms", "1.375"]
        if quiet:
            flags.append("--quiet")
        formats = {"compare-summary": "json", "features": "csv"} if exports else {}

        def outputs(folder, base):
            return [token for option, extension in formats.items()
                    for token in ("--" + option, f"{folder}/{base}.{extension}")]

        # Derive the expected sequence from the child commands, including files
        # that would normally succeed but must be skipped after the first failure.
        records, codes, artifacts = [], [], {}
        stopped = False
        for i, (raw, _, expected) in enumerate(ordered, 1):
            name = os.fsdecode(raw)
            child = run(Path("in") / name, *flags, *outputs("single", i))
            self.assertEqual(child.returncode, expected, (child.args, child.stderr))
            code = None if stopped else child.returncode
            error = None
            if code in (1, 2):
                diagnostic = child.stderr.decode("utf-8").splitlines()[0]
                self.assertTrue(diagnostic.startswith("sweepglass: "))
                error = diagnostic[len("sweepglass: "):]
                self.assertTrue(error.strip())
            row = dict(index=i, name=raw.decode("utf-8", errors="replace"),
                       status=STATUS[code], exit_code=code, error=error)
            if row["name"].encode("utf-8") != raw:
                row["name_hex"] = raw.hex()
            records.append(row)
            codes.append(code)
            if stop and code:
                stopped = True
            for ext in formats.values():
                path = root / "single" / f"{i}.{ext}"
                self.assertEqual(path.is_file(), child.returncode in (0, 3))
                if code in (0, 3):
                    artifacts[f"{name}.{ext}"] = path.read_bytes()

        result = next((s for s in (1, 2, 3) if s in codes), 0)
        summary = dict(total=len(codes), ok=codes.count(0), failed=codes.count(1) + codes.count(2),
                       over_tolerance=codes.count(3), skipped=codes.count(None))
        args = ["--batch", "in", "--batch-report", "review report.json", *flags,
                *outputs("actual", "{name}")]
        if stop:
            args.append("--fail-fast")
        batch = run(*args)
        self.assertEqual(batch.returncode, result, (args, batch.stderr))
        if quiet:
            self.assertEqual(batch.stdout, b"")
        report = json.loads((root / "review report.json").read_text(encoding="utf-8"),
                            object_pairs_hook=unique_keys)
        version = run("--version").stdout.decode("ascii").strip().split()[-1]
        self.assertEqual(report, dict(version=version, files=records,
                                      counts=summary, exit_code=result))
        for number in [report["exit_code"], *report["counts"].values()]:
            self.assertIs(type(number), int)
        for row in report["files"]:
            self.assertIs(type(row["index"]), int)
            if row["exit_code"] is not None:
                self.assertIs(type(row["exit_code"]), int)
        self.assertEqual({p.name for p in (root / "actual").iterdir()}, set(artifacts))
        for name, data in artifacts.items():
            self.assertEqual((root / "actual" / name).read_bytes(), data, name)

    def test_mixed_processing_and_usage_status_precedence(self):
        self.verify([GOOD, OVER, USAGE, BAD, LIMIT])
        self.verify([GOOD, OVER, USAGE, LIMIT], quiet=True)
        # A later usage error must not overwrite an earlier processing error.
        self.verify([(b"00 bad.rf64", BAD[1], 1), OVER, USAGE, LIMIT], quiet=True)

    def test_fail_fast_includes_stopped_job_and_labels_unattempted_jobs(self):
        for first in (OVER, USAGE, BAD):
            with self.subTest(first=first[2]):
                self.verify([GOOD, first, LIMIT], stop=True, quiet=True)

    def test_reference_check_without_individual_exports(self):
        self.verify([GOOD, LIMIT], exports=False)
        self.verify([GOOD, OVER, LIMIT], exports=False, quiet=True)
        self.verify([GOOD, OVER, USAGE, BAD, LIMIT], exports=False, quiet=True, stop=True)

    @unittest.skipUnless(os.name == "posix", "Byte filenames require POSIX")
    def test_raw_order_and_reversible_name_on_invalid_utf8(self):
        self.verify([(b'Z "marked".wav', recording(-512), 0),
                     (b"m\xc3\xa9lange.wav", recording(513), 3),
                     (b"m\xff\xfe.wav", recording(), 0)], quiet=True)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
