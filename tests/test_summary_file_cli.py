"""The measurement summary as a staged destination, alone and in a multi-file run."""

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
START, COUNT = 29, 6587
FILE, STDOUT = "--summary-file", "--summary"
PEERS = ("png", "plot", "peaks", "tracks", "features", "spectrum", "psd", "pitch",
         "events", "labels", "stereo", "coherence", "channel-stats", "waveform",
         "envelope", "delay", "bands", "band-plot", "flux", "onsets", "onset-labels",
         "harmonics", "notes", "note-labels", "midi", "cues", "audio", "aligned-audio",
         "noise-profile", "band-audio", "residual-audio", "float-audio", "matrix", "complex-matrix", "npz",
         "compare", "compare-frames", "pair-audio", "difference-audio", "compare-summary",
         "error-ranges", "error-labels", "loudness", "loudness-history", "loudness-plot", "true-peaks",
         "normalized-audio", "mel", "mfcc", "mel-png", "mel-plot", "mfcc-deltas", "features-npz",
         "chroma", "chroma-png", "chroma-plot", "triads", "chords", "chord-labels")


def recording(broken=False):
    rate = 16000
    tag, bits, stride = (3, 32, 8) if broken else (1, 16, 4)
    fmt = struct.pack("<HHIIHH", tag, 2, rate, stride * rate, stride, bits)
    data = bytearray()
    for i in range(START + COUNT):
        value = round(13000 * math.sin(math.tau * 500 * i / rate))
        if i == START + COUNT - 1:
            value = 32000  # Outside the last complete analysis window.
        if broken:
            right = float("nan") if value == 32000 else 0
            data.extend(struct.pack("<ff", value / 32768, right))
        else:
            data.extend(struct.pack("<hh", value, 0))
    body = b"WAVEfmt " + struct.pack("<I", len(fmt)) + fmt
    body += b"data" + struct.pack("<I", len(data)) + data
    return b"RIFF" + struct.pack("<I", len(body)) + body


class SummaryFileCliTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="private summary file ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "input track.wav"
        self.source.write_bytes(recording())
        self.reference = self.root / "reference track.wav"
        self.reference.write_bytes(self.source.read_bytes())
        self.target = self.root / "measurements A7.json"
        self.grid = ("--start-sample", START, "--channel", 1, "--window-ms", 25,
                     "--hop-ms", 10, "--fft", "auto")

    def snapshot(self):
        return {p.name: (p.stat().st_ino, p.stat().st_mtime_ns,
                         sorted(item.name for item in p.iterdir()) if p.is_dir() else p.read_bytes())
                for p in self.root.iterdir()}

    def invoke(self, *args, code=0, prefix=()):
        before = self.snapshot() if code in (1, 2) else None
        cmd = [str(item) for item in (*prefix, BINARY, self.source, *args)]
        result = subprocess.run(cmd, cwd=self.root, capture_output=True, timeout=20)
        if prefix and result.returncode == 77:
            self.skipTest("host does not support a child file-size limit")
        self.assertEqual(result.returncode, code, f"{cmd!r}\n{result.stderr}")
        if before is not None:
            self.assertEqual(self.snapshot(), before)
            self.assertEqual(result.stdout, b"")
            self.assertIn(b"sweepglass:", result.stderr)
            return result.stderr.decode()
        self.assertEqual(result.stderr, b"")
        if "--quiet" in args:
            self.assertEqual(result.stdout, b"")
        return result.stdout

    def export(self, names, *args, code=0):
        with tempfile.TemporaryDirectory(dir=self.root) as folder:
            paths = {name: Path(folder) / name for name in names}
            flags = [token for key, path in paths.items() for token in ("--" + key, path)]
            stdout = self.invoke(*args, *flags, code=code)
            self.assertEqual(set(Path(folder).iterdir()), set(paths.values()))
            return stdout, {name: path.read_bytes() for name, path in paths.items()}

    def test_standalone_quiet_forced_and_simultaneous_stdout(self):
        page = subprocess.check_output([BINARY, "--help", FILE], cwd=self.root, timeout=10)
        self.assertIn(FILE.encode(), page)
        args = (*self.grid, "--prominence-db", 3, "--peak-spacing-hz", 200, "--top", 2)
        expected = self.invoke(*args, STDOUT)
        human = self.invoke(*args, FILE, self.target)
        self.assertIn(self.target.name.encode(), human)
        self.assertFalse(human.lstrip().startswith(b"{"))
        self.assertEqual(self.target.read_bytes(), expected)
        measured = json.loads(expected)
        self.assertEqual(measured["signal"]["peak_sample"], START + COUNT - 1)
        self.assertGreater(measured["stft"]["ignored_tail_samples"], 0)
        self.assertTrue(measured["peaks"])
        for name in (self.root.name, self.source.name, self.target.name):
            self.assertNotIn(name.encode(), expected)
        self.invoke(*args, FILE, self.target, "--force", "--quiet")
        self.assertEqual(self.target.read_bytes(), expected)
        self.target.write_bytes(b"replace me")
        both = self.invoke(STDOUT, *args, FILE, self.target, "--force")
        self.assertEqual(both, expected)
        self.assertEqual(self.target.read_bytes(), both)

    def test_summary_file_and_all_prior_exports_match_stdout_run_on_status_three(self):
        args = (*self.grid, "--min-hz", 250, "--max-hz", 1750,
                "--loudness-mode", "program", "--loudness-range",
                "--target-lufs", -23, "--noise-range", "0:1200", "--noise-estimator", "robust",
                "--reference", self.reference, "--reference-channel", 2, "--check-error", .001,
                "--error-gap", 2, "--embed-cues", "errors", "--mark-errors",
                "--max-width", 6, "--max-height", 12, "--columns", 16, "--fundamental-hz", 500,
                "--refine", "--phase", "--reassign", "--log-frequency", "--reassign-image",
                "--overlay-tracks", 2, "--floor-db", -30, "--top", 2)
        expected, prior = self.export(PEERS, *args, STDOUT, code=3)
        _, combined = self.export((*PEERS, "summary-file"), *args, "--quiet", code=3)
        self.assertEqual(combined["summary-file"], expected)
        for name in PEERS:
            self.assertEqual(combined[name], prior[name], name)
        check = ("--reference", self.reference, "--reference-channel", 2, "--check-error", 0)
        report = self.root / "comparison.json"
        printed = self.invoke(*self.grid, *check, STDOUT, FILE, self.target,
                              "--compare-summary", report, code=3)
        self.assertEqual(printed, self.target.read_bytes())
        self.assertFalse(json.loads(report.read_bytes())["within_limit"])
        self.assertIn("signal", json.loads(printed))
        self.invoke(*self.grid, *check, FILE, self.target, "--force", "--quiet", code=3)
        self.assertEqual(printed, self.target.read_bytes())

    def test_usage_conflicts_and_destination_protection(self):
        self.target.write_bytes(b"previous report")
        for flags in ((FILE,), (FILE, self.target, FILE, "other.json"),
                      (FILE, self.target, "--inspect"), (STDOUT, FILE, self.target, "--quiet"),
                      (FILE, self.target, "--phase"), (FILE, self.target, "--refine"),
                      (FILE, self.target, "--peak-spacing-hz", 8100)):
            with self.subTest(flags=flags):
                self.invoke("--force", *flags, code=2)
        self.invoke(STDOUT, FILE, self.target, "--audio", "new.wav", code=1)
        for flags in ((FILE, self.source),
                      (FILE, self.reference, "--reference", self.reference, "--check-error", 0),
                      (FILE, self.reference, "--noise-file", self.reference, "--noise-profile", "profile"),
                      (FILE, self.target, "--features", "./" + self.target.name),
                      (FILE, self.target, "--reference", self.reference,
                       "--compare-summary", self.target),
                      (FILE, "missing/report.json", "--features", self.target),
                      (FILE, self.target, "--features", "missing/features.csv")):
            with self.subTest(flags=flags):
                self.invoke(*self.grid, STDOUT, "--force", *flags, code=1)

    def test_force_refuses_hardlinked_source_and_shared_output_inode(self):
        prior = self.root / "existing.csv"
        prior.write_bytes(b"prior table")
        try:
            os.link(self.source, self.target)
            os.link(prior, self.root / "alias.json")
        except (OSError, NotImplementedError) as error:
            self.skipTest(str(error))
        self.invoke(FILE, self.target, "--force", "--quiet", code=1)
        self.invoke(FILE, "alias.json", "--features", prior, STDOUT, "--force", code=1)

    def test_invalid_ignored_tail_rejects_file_alone_or_with_siblings(self):
        self.source.write_bytes(recording(broken=True))
        args = (*self.grid, "--allow-float")
        prior = self.root / "frames.csv"
        self.invoke(*args, "--features", prior, "--quiet")
        self.target.write_bytes(b"old summary")
        for also in (("--quiet",), (STDOUT, "--features", prior, "--png", "new.png")):
            error = self.invoke(*args, FILE, self.target, "--force", *also, code=1)
            self.assertIn(str(START + COUNT - 1), error)
        good = self.invoke(*args, "--end-sample", START + COUNT - 1,
                           FILE, self.target, "--force", STDOUT)
        self.assertEqual(good, self.target.read_bytes())

    @unittest.skipUnless(hasattr(resource, "RLIMIT_FSIZE") and hasattr(signal, "SIGXFSZ"),
                         "requires a POSIX child file-size limit")
    def test_last_report_byte_fails_before_any_publication_or_stdout(self):
        # A header-only cue table fits. Only the report exceeds the child limit.
        baseline = self.invoke(*self.grid, STDOUT)
        prior = self.root / "cues.csv"
        self.invoke(*self.grid, "--cues", prior, "--quiet")
        self.assertLess(prior.stat().st_size, len(baseline) - 1)
        self.target.write_bytes(b"old JSON")
        prior.write_bytes(b"old table")
        launcher = """
import os, resource, signal, sys
try:
    limit = int(sys.argv[1])
    signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
    resource.setrlimit(resource.RLIMIT_FSIZE, (limit, limit))
except (ValueError, OSError):
    sys.exit(77)
os.execv(sys.argv[2], sys.argv[2:])
"""
        self.invoke(*self.grid, "--cues", prior, FILE, self.target, STDOUT, "--force",
                    prefix=(sys.executable, "-B", "-c", launcher, len(baseline) - 1), code=1)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
