"""Selection-relative error and peak cues in exported WAVs."""

import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
import wave


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
EMBED = "--embed-cues"
WAVS = ("audio", "float-audio", "band-audio", "residual-audio",
        "pair-audio", "difference-audio", "aligned-audio")
# The first range's equal-magnitude opposite peaks at 2 and 5 must pick 2.
POINTS = {"errors": (1, 9, 510, 556), "error-peaks": (2, 9, 513, 556)}
RATE, START, OTHER, COUNT = 8000, 21, 33, 557
EDITS = {0: .125, 1: -.25, 2: .5, 5: -.5, 9: -.5, 510: .25, 513: -.5, 556: .375}
PEERS = ("png", "plot", "peaks", "tracks", "features", "spectrum", "psd", "pitch",
         "events", "labels", "stereo", "coherence", "channel-stats", "waveform",
         "envelope", "delay", "bands", "band-plot", "flux", "onsets", "onset-labels",
         "harmonics", "notes", "note-labels", "midi", "cues", "audio", "aligned-audio",
         "noise-profile", "band-audio", "residual-audio", "float-audio", "matrix", "complex-matrix", "npz",
         "compare", "compare-frames", "pair-audio", "difference-audio", "compare-summary",
         "error-ranges", "error-labels")


def recording(reference=False, broken=False):
    # Edits at 513 and 556 are outside every complete STFT window. A
    # malformed final reference sample must still stop a cues-only run.
    start = OTHER if reference else START
    data = bytearray()
    for n in range(-start, COUNT):
        value = (0, .125, .25, .125, 0, -.125, -.25, -.125)[n % 8] if n // 128 in (0, 2) else 0
        if reference:
            value += EDITS.get(n, 0)
            data.extend(struct.pack("<d", float("nan") if broken and n == COUNT - 1 else value))
        else:
            data.extend(struct.pack("<hh", 4096, int(value * 32768)))
    tag, channels, stride, bits = (3, 1, 8, 64) if reference else (1, 2, 4, 16)
    fmt = struct.pack("<4sIHHIIHH", b"fmt ", 16, tag, channels, RATE, RATE * stride, stride, bits)
    body = b"WAVE" + fmt + struct.pack("<4sI", b"data", len(data)) + data
    if not reference:
        points = (START, START + 136, START + COUNT)
        cues = b"".join(struct.pack("<II4sIII", i, k, b"data", 0, 0, k) for i, k in enumerate(points))
        body += struct.pack("<4sII", b"cue ", 4 + len(cues), len(points)) + cues
    return b"RIFF" + struct.pack("<I", len(body)) + body


class ErrorCueCliTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="sg_error_cues ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / "input_Q45.wav"
        self.ref = self.root / "reference_K63.wav"
        self.source.write_bytes(recording())
        self.ref.write_bytes(recording(True))
        self.primary = ("--channel", 2, "--start-sample", START, "--window", 128, "--fft", 256, "--hop", 64)
        self.args = (*self.primary, "--allow-float", "--reference", self.ref, "--reference-start", OTHER)

    def snapshot(self):
        return {p.name: (p.stat().st_ino, p.stat().st_mtime_ns, p.read_bytes())
                for p in self.root.iterdir()}

    def invoke(self, *args, code=0):
        before = self.snapshot() if code in (1, 2) else None
        cmd = [str(item) for item in (BINARY, self.source, *args)]
        result = subprocess.run(cmd, cwd=self.root, capture_output=True, timeout=20)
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

    def check_wav(self, data, plain, points, lag=0):
        # For these small WAVs only the RIFF size and trailing cue chunk change.
        lo, hi = max(0, -lag), COUNT - max(0, lag)
        selected = [(i, n - lo) for i, n in enumerate(points, 1) if lo <= n <= hi]
        entries = b"".join(struct.pack("<II4sIII", i, n, b"data", 0, 0, n) for i, n in selected)
        chunk = struct.pack("<4sII", b"cue ", 4 + len(entries), len(selected)) + entries if entries else b""
        expected = b"RIFF" + struct.pack("<I", len(plain) + len(chunk) - 8) + plain[8:] + chunk
        self.assertEqual(data, expected)

    def test_embedding_keeps_all_peer_exports_and_range_ids(self):
        args = (*self.args, "--summary", "--check-error", .125, "--error-gap", 2,
                "--lag-samples", -5, "--mark-cues", "--mark-errors", "--fundamental-hz", 250,
                "--max-width", 4, "--max-height", 8, "--columns", 16, "--noise-range", "0:256")
        stdout, plain = self.export(PEERS, *args, code=3)
        self.assertEqual(len(plain["error-ranges"].splitlines()), 5)
        self.assertEqual(json.loads(plain["compare-summary"])["exceeded_samples"], 7)
        for mode, points in POINTS.items():
            measured, marked = self.export(PEERS, *args, EMBED, mode, code=3)
            self.assertEqual(measured, stdout)
            for name, data in plain.items():
                with self.subTest(mode=mode, export=name):
                    if name in WAVS:
                        self.check_wav(marked[name], data, points, -5 if name == "aligned-audio" else 0)
                    else:
                        self.assertEqual(marked[name], data)

    def test_each_wav_alone_and_no_cues_on_a_clean_pass(self):
        args = (*self.args, "--error-limit", .125, "--error-gap", 2, "--quiet")
        _, plain = self.export(WAVS, *self.args, "--lag-samples", 47, "--quiet")
        for mode, points in POINTS.items():
            for name in WAVS:
                with self.subTest(mode=mode, export=name):
                    # At +47 the end boundary is 510, admitting the third
                    # range start at EOF but excluding its later peak.
                    lag = 47 if name == "aligned-audio" else 0
                    alignment = ("--lag-samples", lag) if lag else ()
                    _, result = self.export((name,), *args, *alignment, EMBED, mode)
                    self.check_wav(result[name], plain[name], points, lag)
            _, clean = self.export(WAVS, *self.args, "--lag-samples", 47, "--quiet",
                                   "--check-error", .5, EMBED, mode)
            self.assertEqual(clean, plain)

    def test_inspection_predicts_sizes_without_reading_samples(self):
        self.ref.write_bytes(recording(True, broken=True))
        before = self.snapshot()
        for mode in POINTS:
            for n, gap in ((1, 0), (COUNT, 0), (COUNT, 2), (COUNT, 0xffffffff)):
                plan = json.loads(self.invoke(*self.args, "--inspect", "--end-sample", START + n,
                                              EMBED, mode, "--error-limit", .125, "--error-gap", gap))
                bound = 1 + (n - 1) // (gap + 2)
                self.assertEqual(plan["csv"]["error_ranges_upper_bound"], bound)
                for parent, key, header, stride in ((plan, "audio", 44, 4), (plan, "float_audio", 58, 8),
                                                    (plan, "aligned_audio", 44, 8),
                                                    (plan["comparison"], "pair_audio", 58, 16),
                                                    (plan["comparison"], "difference_audio", 58, 8)):
                    item = parent[key]
                    self.assertEqual(item["cue_source"], mode)
                    self.assertIsNone(item["cue_count"])
                    self.assertIsNone(item["file_bytes"])
                    self.assertEqual(item["cue_count_upper_bound"], bound)
                    self.assertEqual(item["file_bytes_upper_bound"], header + n * stride + 12 + 24 * bound)
        self.assertEqual(self.snapshot(), before)

    def test_dependencies_protection_and_bad_tail(self):
        prior = self.root / "old.wav"
        prior.write_bytes(b"previous version")
        for mode in POINTS:
            flags = (EMBED, mode)
            for args in (("--inspect",), ("--audio", prior, "--force")):
                self.invoke(*flags, *args, code=2)
            for args in (("--inspect", "--check-error", 0), ("--inspect", "--error-limit", 3),
                         ("--error-ranges", "new"), ("--plot", "marked", "--mark-errors"),
                         ("--compare-summary", "summary"), ("--audio", "new", "--copy-cues"),
                         ("--audio", "new", "--error-gap", -1), ("--audio", "new", "--event-db", -50)):
                self.invoke(*self.args, *flags, *args, code=2)
            run = (*self.args, *flags, "--check-error", 0, "--summary")
            self.invoke(*run, "--audio", prior, "--error-labels", "new", code=1)
            for protected in (self.source, self.ref, "./old.wav"):
                self.invoke(*run, "--audio", prior, "--float-audio", protected, "--force", code=1)
        self.ref.write_bytes(recording(True, broken=True))
        for mode in POINTS:
            msg = self.invoke(*self.args, "--audio", prior, "--force", EMBED, mode, "--features", "new",
                              "--summary", code=1)
            self.assertIn(f"sample {OTHER + COUNT - 1}", msg)

    def test_cue_cap_is_bounded_at_inspection_and_atomic_at_execution(self):
        # 131,073 mono PCM8 samples, alternating bad and good, ending bad.
        data = b"\xc0\x80" * 65536 + b"\xc0"
        for path, pcm in ((self.source, data), (self.ref, b"\x80" * len(data))):
            with wave.open(str(path), "wb") as stream:
                stream.setparams((1, 1, RATE, 0, "NONE", "not compressed"))
                stream.writeframes(pcm)
        old = self.root / "previous.wav"
        old.write_bytes(b"old audio")
        for mode in POINTS:
            args = ("--reference", self.ref, EMBED, mode)
            plan = json.loads(self.invoke(*args, "--inspect"))
            self.assertEqual(plan["csv"]["error_ranges_upper_bound"], 65537)
            self.assertEqual(plan["audio"]["cue_count_upper_bound"], 65536)
            self.assertEqual(plan["audio"]["file_bytes_upper_bound"], 44 + 4 * len(data) + 12 + 24 * 65536)
            error = self.invoke(*args, "--audio", old, "--compare-summary", "new", "--force",
                                "--quiet", "--check-error", 0, code=1)
            self.assertIn("cue", error.lower())
        # The exact limit must still succeed. Inspect the last entry only.
        self.invoke("--reference", self.ref, EMBED, "error-peaks", "--end-sample", len(data) - 1,
                    "--audio", old, "--force", "--quiet")
        with old.open("rb") as stream:
            stream.seek(-24, 2)
            self.assertEqual(struct.unpack("<II4sIII", stream.read()), (65536, 131070, b"data", 0, 0, 131070))


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
