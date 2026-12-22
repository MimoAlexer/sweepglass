"""Black-box directory discovery, output planning, and per-recording publication."""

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
BATCH = ("--batch", "input")
REPORT = ("--summary-file", "out/{name}.json")
PEERS = ("png", "plot", "peaks", "tracks", "features", "spectrum", "psd", "pitch",
         "events", "labels", "stereo", "coherence", "channel-stats", "waveform",
         "envelope", "delay", "bands", "band-plot", "flux", "onsets", "onset-labels",
         "harmonics", "notes", "note-labels", "midi", "cues", "audio", "aligned-audio",
         "noise-profile", "band-audio", "residual-audio", "float-audio", "matrix", "complex-matrix", "npz",
         "compare", "compare-frames", "pair-audio", "difference-audio", "compare-summary",
         "error-ranges", "error-labels", "loudness", "loudness-history", "loudness-plot", "true-peaks",
         "normalized-audio", "mel", "mfcc", "mel-png", "mel-plot", "mfcc-deltas", "features-npz",
         "chroma", "chroma-png", "chroma-plot", "triads", "chords", "chord-labels", "summary-file")


def recording(rate=16000, count=751, *, rf64=False, frequency=500):
    fmt = struct.pack("<4sIHHIIHH", b"fmt ", 16, 1, 2, rate, 4*rate, 4, 16)
    data = b"".join(struct.pack("<hh", round(13000 * math.sin(math.tau * frequency * i / rate)), 0)
                    for i in range(count))
    if rf64:
        ds64 = struct.pack("<4sIQQQI", b"ds64", 28, len(data) + 72, len(data), count, 0)
        return b"RF64\xff\xff\xff\xffWAVE" + ds64 + fmt + b"data\xff\xff\xff\xff" + data
    body = b"WAVE" + fmt + struct.pack("<4sI", b"data", len(data)) + data
    return b"RIFF" + struct.pack("<I", len(body)) + body


class BatchCliTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="batch checks ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.input = self.root / "input"
        self.out = self.root / "out"
        self.input.mkdir()
        self.out.mkdir()

    def add(self, name, data=None):
        source = self.input / name
        source.write_bytes(recording() if data is None else data)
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

    def invoke(self, *args, code=0, protected=False):
        before = self.snapshot() if protected else None
        cmd = [str(token) for token in (BINARY, *args)]
        p = subprocess.run(cmd, cwd=self.root, capture_output=True, timeout=30)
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

    def test_discovery_order_literal_names_and_rate_dependent_grids(self):
        # Include a real RF64 container, a dotted stem and a literal template token.
        names = ("A two.WaVe", "Z.{stem}.rf64", "a.last.WAV")
        rates = (8000, 16000, 22050)
        for i in (2, 1, 0):
            self.add(names[i], recording(rates[i], rf64=(i == 1)))
        self.add("notes.txt", b"bad")
        self.add("other.wav.tmp", b"bad")
        nested = self.input / "subtree.wav"
        nested.mkdir()
        (nested / "child.wav").write_bytes(b"bad")
        grid = ("--window-ms", 25, "--hop-ms", 10, "--fft", "auto")
        stdout, _ = self.invoke(*BATCH, *REPORT, "--features", "out/{stem}--{stem}.csv", *grid)
        positions = [stdout.index(name.encode()) for name in names]
        self.assertEqual(positions, sorted(positions))
        expected = set()
        for name, rate in zip(names, rates):
            stem = Path(name).stem
            expected.update((name + ".json", f"{stem}--{stem}.csv"))
            report = (self.out / (name + ".json")).read_bytes()
            self.assertEqual(json.loads(report)["sample_rate_hz"], rate)
            baseline, _ = self.invoke(self.input / name, *grid, "--summary")
            self.assertEqual(report, baseline)
        self.assertEqual({p.name for p in self.out.iterdir()}, expected)

    def test_symlinks_ignored_and_control_bytes_not_echoed(self):
        safe = self.add("one.wav")
        self.add("bell\x07.wav")
        try:
            (self.input / "linked.wav").symlink_to(safe)
            (self.input / "dangling.WAVE").symlink_to(self.root / "absent")
        except (NotImplementedError, OSError) as error:
            self.skipTest(str(error))
        stdout, stderr = self.invoke(*BATCH, *REPORT)
        self.assertNotIn(b"\x07", stdout + stderr)
        self.assertEqual({p.name for p in self.out.iterdir()}, {"one.wav.json", "bell\x07.wav.json"})

    def test_control_byte_in_existing_destination_is_escaped_at_preflight(self):
        self.add("A.wav")
        self.add("bell\x07.wav")
        (self.out / "bell\x07.wav.json").write_bytes(b"previous results")
        stdout, stderr = self.invoke(*BATCH, *REPORT, code=1, protected=True)
        self.assertIn(b"bell", stderr)
        self.assertNotIn(b"\x07", stdout + stderr)

    def test_batch_only_options_and_invalid_templates(self):
        source = self.add("valid.wav")
        (self.out / "file").write_bytes(b"preserve this")
        for flags in (("--help", "--batch"), ("--help", "--fail-fast")):
            page, _ = self.invoke(*flags, protected=True)
            self.assertIn(flags[-1].encode(), page)
        for args in (("--batch",), (source, "--fail-fast", "--summary"), (*BATCH, source, *REPORT),
                     (*BATCH, *BATCH, *REPORT), (*BATCH, "--summary", *REPORT),
                     (*BATCH, "--inspect", "--quiet"), (*BATCH, "--inspect", *REPORT),
                     (*BATCH, "--fail-fast", "--fail-fast", *REPORT),
                     (*BATCH, *REPORT, "--audio", "out/no-tokens.wav")):
            with self.subTest(args=args):
                self.invoke(*args, code=2, protected=True)
        for bad in ("out/file", "out/{unknown}.csv", "out/{stem}.{unknown}.csv",
                    "out/{name}/{stem}.txt", "out/{stem}/literal", "out/{name", "out/{}.csv"):
            with self.subTest(template=bad):
                self.invoke(*BATCH, "--features", bad, "--force", "--quiet", code=2, protected=True)

    def test_missing_non_directory_or_empty_input(self):
        ordinary = self.root / "single.wav"
        ordinary.write_bytes(recording())
        self.add("unrecognized.aiff")
        for path in (self.root / "missing", ordinary, self.input):
            with self.subTest(directory=path):
                self.invoke("--batch", path, *REPORT, "--quiet", code=1, protected=True)

    def test_last_target_conflict_and_overwrite_of_another_recording_are_global(self):
        for name in ("A.wav", "Z.wav", "new-Z.wav"):
            self.add(name)
        # The final destination already exists, after two clear candidates.
        (self.out / "new-Z.wav.json").write_bytes(b"do not overwrite")
        self.invoke(*BATCH, *REPORT, "--features", "out/{stem}.csv", code=1, protected=True)
        self.invoke(*BATCH, "--audio", "input/new-{name}", *REPORT,
                    "--force", "--quiet", code=1, protected=True)
        # Fixed inputs on disk are also protected against every expanded output.
        ref = self.out / "Z.wav"
        ref.write_bytes(recording())
        for fixed in (("--reference", ref, "--compare-summary", "out/{name}"),
                      ("--noise-file", ref, "--noise-profile", "out/{name}")):
            self.invoke(*BATCH, "--fft", 128, *fixed, *REPORT, "--force", code=1, protected=True)
        self.invoke(*BATCH, *REPORT, "--features", "out/{stem}.csv", "--force", "--quiet")
        self.assertIn("signal", json.loads((self.out / "new-Z.wav.json").read_bytes()))

    def test_stem_collision_and_cross_expansion_precede_every_write(self):
        self.add("A.wav")
        self.add("Z.wav")
        self.add("Z.wav.wav")
        # name(Z.wav) == stem(Z.wav.wav) even though each export alone is unique.
        for extra in (("--features", "out/{name}.one", "--peaks", "out/{stem}.one"),
                      ("--audio", "out/{name}", "--plot", "out/./{name}")):
            self.invoke(*BATCH, *REPORT, *extra, "--force", code=1, protected=True)
        self.add("Z.wave")
        self.invoke(*BATCH, *REPORT, "--features", "out/{stem}.csv", "--force", code=1, protected=True)
        self.invoke(*BATCH, *REPORT, "--quiet")
        self.assertEqual(len(list(self.out.iterdir())), 4)

    def test_cross_expansion_through_a_symlinked_parent(self):
        self.add("A.wav")
        self.add("B.wav")
        self.add("B.wav.wave")
        try:
            (self.root / "alias").symlink_to(self.out, target_is_directory=True)
        except (NotImplementedError, OSError) as error:
            self.skipTest(str(error))
        self.invoke(*BATCH, "--features", "out/{name}.csv", "--psd", "alias/{stem}.csv",
                    "--force", code=1, protected=True)

    def test_shared_output_inodes_and_hard_link_to_another_source(self):
        first = self.add("A.wav")
        self.add("B.wav")
        self.add("Z.wav")
        (self.out / "B.wav.json").write_bytes(b"old results")
        try:
            os.link(self.out / "B.wav.json", self.out / "Z.wav.json")
            os.link(first, self.out / "Z.wav.csv")
        except (NotImplementedError, OSError) as error:
            self.skipTest(str(error))
        self.invoke(*BATCH, *REPORT, "--force", code=1, protected=True)
        self.invoke(*BATCH, "--features", "out/{name}.csv", "--force", code=1, protected=True)

    def test_io_usage_and_comparison_statuses_continue_or_stop_in_byte_order(self):
        # Z comes before a in byte order. Comparison failures publish their files.
        good = recording()
        reference = self.root / "reference.wav"
        reference.write_bytes(good)
        self.add("a2.wav", good)
        self.add("A.wav", good)
        cases = ((1, b"not a WAV", ()),
                 (2, recording(count=8), ("--start-sample", 32)),
                 (3, recording(frequency=750), ("--reference", reference, "--check-error", 0)))
        for code, middle, options in cases:
            self.add("Z.wav", middle)
            for stop in (False, True):
                with self.subTest(status=code, fail_fast=stop):
                    originals = {}
                    for stem in ("A", "Z", "a2"):
                        for ext in ("json", "csv"):
                            path = self.out / f"{stem}.{ext}"
                            path.write_bytes(b"old result")
                            originals[path] = path.stat().st_ino
                    extra = ("--fail-fast",) if stop else ()
                    self.invoke(*BATCH, "--summary-file", "out/{stem}.json", "--features",
                                "out/{stem}.csv", "--fft", 256, "--force", "--quiet",
                                *options, *extra, code=code)
                    self.assertEqual(set(self.out.iterdir()), set(originals))
                    for path, inode in originals.items():
                        published = {"A": True, "Z": code == 3, "a2": not stop}[path.stem]
                        if not published:
                            self.assertEqual(path.read_bytes(), b"old result")
                            self.assertEqual(path.stat().st_ino, inode)
                        elif path.suffix == ".json":
                            self.assertIn("signal", json.loads(path.read_bytes()))
                        else:
                            self.assertTrue(path.read_bytes().startswith(b"frame,start_sample,"))

    def test_mixed_result_priority_and_totals(self):
        reference = self.root / "reference.wav"
        reference.write_bytes(recording())
        self.add("A.wav", recording(frequency=750))
        self.add("C.wav", recording(count=8))
        self.add("Z.wav")
        flags = (*BATCH, *REPORT, "--reference", reference, "--start-sample", 32,
                 "--check-error", 0, "--force")
        for code in (2, 1):
            if code == 1:
                self.add("B.wav", b"broken")
            stdout, error = self.invoke(*flags, code=code)
            self.assertIn(b"C.wav", error)
            if code == 1:
                self.assertIn(b"B.wav", error)
            self.assertIn(b"1 ok", stdout)
            self.assertIn(b"1 over tolerance", stdout)
            self.assertIn((b"2 failed" if code == 1 else b"1 failed"), stdout)
            self.assertIn(b"0 skipped", stdout)
            self.assertEqual({p.name for p in self.out.iterdir()}, {"A.wav.json", "Z.wav.json"})
        stopped, _ = self.invoke(*flags, "--fail-fast", code=3)
        self.assertIn(b"3 skipped", stopped)

    def test_every_file_export_matches_individual_commands_with_fixed_inputs(self):
        # Braces in a reference filename are literal, even in a batch.
        fixed = self.root / "room-{name}.wav"
        fixed.write_bytes(recording(count=6720))
        sources = (self.add("one.wav", recording(count=6507)),
                   self.add("two.wave", recording(count=6616, frequency=700)))
        args = ("--channel", 1, "--window-ms", 25, "--hop-ms", 10, "--fft", "auto",
                "--min-hz", 250, "--max-hz", 1750,
                "--quiet", "--loudness-mode", "program", "--loudness-range",
                "--target-lufs", -23, "--noise-file", fixed, "--noise-range", "0:1200", "--noise-estimator", "robust",
                "--reference", fixed, "--reference-channel", 2, "--check-error", .001,
                "--error-gap", 2, "--embed-cues", "errors", "--mark-errors",
                "--max-width", 6, "--max-height", 12, "--columns", 16, "--fundamental-hz", 500,
                "--refine", "--phase", "--reassign", "--log-frequency", "--reassign-image",
                "--overlay-tracks", 2, "--floor-db", -30, "--top", 2)

        def flags(folder, name):
            return [v for item in PEERS for v in ("--" + item, folder / f"{name}.{item}")]

        self.invoke(*BATCH, *flags(self.out, "{name}"), *args, code=3)
        self.assertEqual(len(list(self.out.iterdir())), len(PEERS) * len(sources))
        for source in sources:
            with tempfile.TemporaryDirectory(dir=self.root) as tmp:
                self.invoke(source, *flags(Path(tmp), source.name), *args, code=3)
                for item in PEERS:
                    name = source.name + "." + item
                    self.assertEqual((self.out / name).read_bytes(), (Path(tmp) / name).read_bytes(), name)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
