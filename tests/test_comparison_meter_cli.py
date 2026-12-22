"""File-based comparison reports and the distinct success-with-mismatch exit."""

import json
import math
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
REPORT, CHECK = "--compare-summary", "--check-error"
COUNT, START, OTHER = 655, 13, 237
GRID = ("--window", 128, "--fft", 256, "--hop", 37)
EDITS = {0: 4096, 117: -8192, 649: 16384, 654: -12288}
PEERS = ("png", "plot", "peaks", "tracks", "features", "spectrum", "psd", "pitch",
         "events", "labels", "stereo", "coherence", "channel-stats", "waveform",
         "envelope", "delay", "bands", "band-plot", "flux", "onsets", "onset-labels",
         "harmonics", "notes", "note-labels", "midi", "cues", "audio", "aligned-audio",
         "noise-profile", "band-audio", "residual-audio", "float-audio", "matrix", "complex-matrix", "npz",
         "compare", "compare-frames", "pair-audio", "difference-audio")


def recording(reference=False, *, changes=True, bad_tail=False):
    # Primary FC is the first of two channels. Reference SR is the last
    # of three. The largest change and the final change are in the nine
    # selected samples beyond the last complete analysis window.
    start, mask, channels = (OTHER, 0x601, 3) if reference else (START, 0x204, 2)
    stride = channels * 2
    fmt = struct.pack("<HHIIHHHHI", 0xfffe, channels, 8192, 8192 * stride, stride, 16, 22, 12, mask)
    fmt += bytes.fromhex("01000000 0000 1000 8000 00aa00389b71")
    data = bytearray()
    for i in range(-start, COUNT):
        value = (0, 2048, 4096, 6144, 0, -6144, -4096, -2048)[i % 8]
        pad = int(bad_tail and i == COUNT - 1)
        if reference:
            delta = EDITS.get(i, 0) if changes else 0
            data.extend(struct.pack("<hhh", 8192 | pad, -2048, value + delta))
        else:
            data.extend(struct.pack("<hh", value, -4096 | pad))
    body = b"WAVEfmt " + struct.pack("<I", len(fmt)) + fmt + b"data" + struct.pack("<I", len(data)) + data
    return b"RIFF" + struct.pack("<I", len(body)) + body


def endpoint(value):
    fmt = struct.pack("<4sIHHIIHH", b"fmt ", 16, 3, 1, 8192, 65536, 8, 64)
    body = b"WAVE" + fmt + struct.pack("<4sId", b"data", 8, value)
    return b"RIFF" + struct.pack("<I", len(body)) + body


def unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate JSON key")
    return result


def reject(text):
    raise ValueError("invalid JSON constant: " + text)


class ComparisonMeterCliTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="private_R91 ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "recording_T15.wav"
        self.ref = self.root / "original_Q22.wav"
        self.source.write_bytes(recording())
        self.ref.write_bytes(recording(True))
        self.report = self.root / "test result_V46.json"
        self.settings = (*GRID, "--start-sample", START, "--channel", "fc", "--reference", self.ref,
                         "--reference-start", OTHER, "--reference-channel", "sr")

    def snapshot(self):
        return {p.name: (p.stat().st_ino, p.stat().st_mtime_ns, p.read_bytes())
                for p in self.root.iterdir()}

    def invoke(self, *args, code=0, prefix=()):
        before = self.snapshot() if code in (1, 2) else None
        cmd = [*prefix, BINARY, self.source, *args]
        result = subprocess.run(list(map(str, cmd)), cwd=self.root, capture_output=True, timeout=20)
        if prefix and result.returncode == 77:
            self.skipTest("child file size limit unavailable")
        self.assertEqual(result.returncode, code, f"{cmd!r}\n{result.stderr}")
        if before is not None:
            self.assertEqual(self.snapshot(), before)
            self.assertEqual(result.stdout, b"")
            self.assertIn(b"sweepglass:", result.stderr)
            return result.stderr.decode()
        if "--quiet" in args:
            self.assertEqual(result.stdout, b"")
        self.assertEqual(result.stderr, b"")
        return result.stdout

    def read(self):
        text = self.report.read_text(encoding="utf-8")
        for path in (self.source, self.ref, self.root, self.report):
            self.assertNotIn(path.name, text)
        return json.loads(text, object_pairs_hook=unique, parse_constant=reject)

    def test_report_default_has_no_exit_gate_and_counts_all_real_samples(self):
        output = self.invoke(*self.settings, REPORT, self.report)
        self.assertIn(self.report.name.encode(), output)
        report = self.read()
        plan = json.loads(self.invoke(*self.settings, "--inspect"))
        self.assertEqual(plan["stft"]["ignored_tail_samples"], 9)
        self.assertEqual(report["version"], plan["version"])
        expected = {"samples": COUNT, "start_sample": START, "reference_start_sample": OTHER,
                    "sample_rate_hz": 8192, "channel": "FC", "reference_channel": "SR",
                    "changed_samples": 4, "exceeded_samples": 4, "peak_offset": 649,
                    "first_exceeded_offset": 0, "last_exceeded_offset": 654, "error_limit": 0}
        for key, value in expected.items():
            self.assertEqual(report[key], value, key)
        self.assertIs(report["within_limit"], False)
        self.invoke(*self.settings, REPORT, self.report, "--force", CHECK, 0, "--quiet", code=3)
        self.assertEqual(self.read(), report)
        # Both controls alone must finish without creating implicit destinations.
        before = self.snapshot()
        self.invoke(*self.settings, CHECK, 0, "--quiet", code=3)
        self.invoke(*self.settings, CHECK, 2, "--quiet")
        self.assertEqual(self.snapshot(), before)

    def test_strict_threshold_and_identical_recordings(self):
        for limit in (0, .125, .25, .375, math.nextafter(.5, 0), .5, math.nextafter(.5, 1), 2):
            with self.subTest(limit=limit):
                offsets = [k for k, delta in EDITS.items() if abs(delta) / 32768 > limit]
                self.invoke(*self.settings, REPORT, self.report, "--quiet", "--force",
                            CHECK, limit, code=3 if offsets else 0)
                info = self.read()
                self.assertIs(info["within_limit"], not offsets)
                self.assertEqual(info["error_limit"], limit)
                self.assertEqual((info["changed_samples"], info["exceeded_samples"]), (4, len(offsets)))
                self.assertEqual(info["first_exceeded_offset"], min(offsets, default=None))
                self.assertEqual(info["last_exceeded_offset"], max(offsets, default=None))
        self.ref.write_bytes(recording(True, changes=False))
        self.invoke(*self.settings, CHECK, 0, REPORT, self.report, "--force", "--quiet")
        info = self.read()
        self.assertEqual((info["changed_samples"], info["exceeded_samples"]), (0, 0))
        self.assertIs(info["within_limit"], True)
        self.source.write_bytes(endpoint(1))
        self.ref.write_bytes(endpoint(-1))
        endpoint_args = ("--allow-float", "--reference", self.ref, "--quiet", CHECK)
        self.invoke(*endpoint_args, 2)
        self.invoke(*endpoint_args, math.nextafter(2, 0), code=3)

    def test_status_three_publishes_all_exports_and_keeps_the_primary_summary(self):
        room = self.root / "noise.wav"
        room.write_bytes(recording())
        args = (*self.settings, "--summary", "--phase", "--refine", "--reassign", "--reassign-image",
                "--noise-file", room, "--noise-channel", 1, "--noise-range", "0:512",
                "--noise-estimator", "robust", "--fundamental-hz", 256, "--overlay-tracks", 2,
                "--mark-events", "--mark-onsets", "--mark-cues", "--embed-cues", "notes",
                "--max-width", 7, "--max-height", 16, "--min-hz", 256, "--max-hz", 2048)
        outputs = {name: self.root / name for name in PEERS}
        self.assertEqual(len(outputs), 39)
        flags = [token for key, path in outputs.items() for token in ("--" + key, path)]
        baseline = self.invoke(*args, *flags)
        self.assertEqual(json.loads(baseline)["channel"], "FC")
        expected = {name: path.read_bytes() for name, path in outputs.items()}
        for path in outputs.values():
            path.write_bytes(b"replace me")
        self.report.write_bytes(b"old report")
        measured = self.invoke(*args, *flags, REPORT, self.report, CHECK, .25, "--force", code=3)
        self.assertEqual(measured, baseline)
        for name, path in outputs.items():
            self.assertEqual(path.read_bytes(), expected[name], name)
        self.assertEqual(self.read()["exceeded_samples"], 2)
        self.assertEqual(self.invoke(*self.settings, "--summary", "--min-hz", 256, "--max-hz", 2048,
                                     CHECK, .25, code=3), baseline)
        self.assertEqual(self.invoke(*self.settings, "--summary", "--min-hz", 256, "--max-hz", 2048,
                                     CHECK, .5), baseline)

    def test_late_invalid_sample_beats_an_earlier_mismatch(self):
        self.report.write_bytes(b"old comparison")
        for bad_reference in (True, False):
            self.source.write_bytes(recording(bad_tail=not bad_reference))
            self.ref.write_bytes(recording(True, bad_tail=bad_reference))
            # All complete windows are readable, including an early mismatch.
            self.invoke(*self.settings, "--compare-frames", "frames", "--quiet", "--force")
            for flags in ((CHECK, 0), (REPORT, self.report, CHECK, 0, "--force", "--summary",
                                      "--compare-frames", "frames", "--png", "new.png")):
                error = self.invoke(*self.settings, *flags, code=1)
                index = (OTHER if bad_reference else START) + COUNT - 1
                self.assertIn(f"sample {index}", error)

    def test_usage_errors_and_aliasing_never_publish(self):
        help_text = subprocess.check_output([BINARY, "--help"], text=True, timeout=10)
        for name in (CHECK, REPORT):
            self.assertIn(name, help_text)
        self.report.write_bytes(b"prior table")
        for flags in ((REPORT, self.report, "--force"), (CHECK, 0), (CHECK, 1, "--audio", "out")):
            self.invoke(*flags, code=2)
        for flags in ((REPORT,), (REPORT, ""), (REPORT, "x", REPORT, "y"),
                      (CHECK,), (CHECK, 1, CHECK, 2), ("--inspect", CHECK, 1),
                      ("--inspect", REPORT, "x"), ("--summary", "--quiet", CHECK, .25)):
            with self.subTest(options=flags):
                self.invoke(*self.settings, *flags, code=2)
        for value in ("", "-0.001", "2.000001", "2dB", "1,5", "inf", "-inf", "nan", "1e999"):
            self.invoke(*self.settings, CHECK, value, REPORT, self.report, "--force", code=2)
        base = (*self.settings, CHECK, 0, "--summary")
        self.invoke(*base, REPORT, self.report, "--features", "new", code=1)
        for source in (self.source, self.ref):
            self.invoke(*base, REPORT, source, "--force", code=1)
        for name in ("compare", "compare-frames", "difference-audio", "spectrum"):
            self.invoke(*base, REPORT, self.report, "--" + name, "./" + self.report.name, "--force", code=1)
        self.invoke(*base, REPORT, self.report, "--png", "missing/plot", "--force", code=1)
        try:
            os.link(self.ref, self.root / "alias")
        except (OSError, NotImplementedError) as error:
            self.skipTest(f"hard links unavailable: {error}")
        self.invoke(*base, REPORT, "alias", "--force", code=1)

    @unittest.skipUnless(hasattr(resource, "RLIMIT_FSIZE") and hasattr(signal, "SIGXFSZ"),
                         "requires POSIX file size limits")
    def test_commit_failure_is_an_io_error_even_when_out_of_tolerance(self):
        # Limit only the disposable CLI. Make its report one byte too large
        # so even the final buffered write must succeed before status 3.
        launcher = """
import os, resource, signal, sys
try:
    n = int(sys.argv[1])
    signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
    resource.setrlimit(resource.RLIMIT_FSIZE, (n, n))
except (ValueError, OSError):
    sys.exit(77)
os.execv(sys.argv[2], sys.argv[2:])
"""
        peer = self.root / "cues.csv"
        args = (*self.settings, CHECK, 0, REPORT, self.report, "--cues", peer, "--summary", "--force")
        self.invoke(*args, code=3)
        limit = self.report.stat().st_size - 1
        self.assertGreater(limit, peer.stat().st_size)
        self.report.write_bytes(b"preserve comparison")
        peer.write_bytes(b"preserve cues")
        self.invoke(*args, code=1, prefix=(sys.executable, "-B", "-c", launcher, limit))


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
