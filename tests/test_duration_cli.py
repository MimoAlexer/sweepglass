"""Millisecond CLI settings must resolve exactly like the equivalent sample grid."""

import csv
import json
import math
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
import wave


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
START, COUNT = 29, 6587
WINDOW, HOP, AUTO = "--window-ms", "--hop-ms", ("--fft", "auto")
PEERS = ("png", "plot", "peaks", "tracks", "features", "spectrum", "psd", "pitch",
         "events", "labels", "stereo", "coherence", "channel-stats", "waveform",
         "envelope", "delay", "bands", "band-plot", "flux", "onsets", "onset-labels",
         "harmonics", "notes", "note-labels", "midi", "cues", "audio", "aligned-audio",
         "noise-profile", "band-audio", "residual-audio", "float-audio", "matrix", "complex-matrix", "npz",
         "compare", "compare-frames", "pair-audio", "difference-audio", "compare-summary",
         "error-ranges", "error-labels", "loudness", "loudness-history", "loudness-plot", "true-peaks",
         "normalized-audio", "mel", "mfcc", "mel-png", "mel-plot", "mfcc-deltas", "features-npz",
         "chroma", "chroma-png", "chroma-plot", "triads", "chords", "chord-labels")


def recording(path, rate):
    values = [round(13000 * math.sin(math.tau * 500 * i / rate))
              for i in range(START + COUNT)]
    with wave.open(str(path), "wb") as wav:
        wav.setparams((2, 2, rate, 0, "NONE", "not compressed"))
        wav.writeframes(b"".join(struct.pack("<hh", x, values[i-3] if i >= 3 else 0)
                                 for i, x in enumerate(values)))


class DurationCliTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="duration checks ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "input track.wav"
        recording(self.source, 16000)
        self.reference = self.root / "reference track.wav"
        self.reference.write_bytes(self.source.read_bytes())
        self.grid = ("--start-sample", START, "--channel", 1)

    def snapshot(self):
        return {p.name: (p.stat().st_ino, p.stat().st_mtime_ns,
                         sorted(item.name for item in p.iterdir()) if p.is_dir() else p.read_bytes())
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

    def plan(self, *args):
        before = self.snapshot()
        data = json.loads(self.invoke(*self.grid, *args, "--inspect"))
        self.assertEqual(self.snapshot(), before)
        return data

    def test_help_and_mixed_units_with_or_without_auto(self):
        for name, word in ((WINDOW, WINDOW), (HOP, HOP), ("--fft", "auto")):
            page = subprocess.check_output([BINARY, "--help", name], cwd=self.root, timeout=10)
            self.assertIn(word.encode(), page)
        for flags, m, n, h in (
                ((WINDOW, 25), 400, 2048, 100),
                ((HOP, 10), 2048, 2048, 160),
                ((HOP, 10, *AUTO, "--window", 400), 400, 512, 160),
                ((WINDOW, "25.0625", "--hop", 101, *AUTO), 402, 512, 101),
                (("--hop", 90, WINDOW, "22.500000", "--fft", 1024), 360, 1024, 90),
                ((*AUTO, WINDOW, "32.062499"), 512, 512, 128),
                ((*AUTO, WINDOW, "32.062500"), 514, 1024, 128),
                ((*AUTO, WINDOW, "128.0625"), 2050, 4096, 512),
                ((WINDOW, "0.937500", HOP, "0.031250", *AUTO), 16, 16, 1)):
            with self.subTest(flags=flags):
                actual = self.plan(*flags)
                expected = self.plan("--window", m, "--fft", n, "--hop", h)
                self.assertEqual(actual, expected)

    def test_same_recipe_uses_each_recordings_rate(self):
        for rate, m, n, h in ((8000, 200, 256, 80), (16000, 400, 512, 160),
                              (22050, 552, 1024, 221), (44100, 1102, 2048, 441),
                              (48000, 1200, 2048, 480)):
            with self.subTest(rate=rate):
                recording(self.source, rate)
                recipe = (HOP, "10.000000", *AUTO, WINDOW, 25)
                explicit = ("--window", m, "--fft", n, "--hop", h)
                self.assertEqual(self.plan(*recipe), self.plan(*explicit))
                _, timed = self.export(("features", "pitch"), *self.grid, *recipe, "--quiet")
                _, manual = self.export(tuple(timed), *self.grid, *explicit, "--quiet")
                self.assertEqual(timed, manual)
                rows = csv.DictReader(timed["features"].decode().splitlines())
                starts = list(range(START, START + COUNT - m + 1, h))
                self.assertEqual([int(row["start_sample"]) for row in rows], starts)

    def test_all_exports_and_status_match_explicit_samples(self):
        args = (*self.grid, "--min-hz", 250, "--max-hz", 1750,
                "--summary", "--loudness-mode", "program", "--loudness-range",
                "--target-lufs", -23, "--noise-range", "0:1200", "--noise-estimator", "robust",
                "--reference", self.reference, "--reference-channel", 2, "--check-error", .001,
                "--error-gap", 2, "--embed-cues", "errors", "--mark-errors",
                "--max-width", 6, "--max-height", 12, "--columns", 16, "--fundamental-hz", 500,
                "--refine", "--phase", "--reassign", "--log-frequency", "--reassign-image",
                "--overlay-tracks", 2, "--floor-db", -30, "--top", 2)
        # The window and hop both hit upward ties at this sample rate.
        first, timed = self.export(PEERS, *args, HOP, "6.281250", *AUTO, WINDOW, "25.062500", code=3)
        second, samples = self.export(PEERS, *args, "--fft", 512, "--window", 402, "--hop", 101, code=3)
        self.assertEqual(first, second)
        self.assertEqual(json.loads(first)["stft"]["hop"], 101)
        for name in PEERS:
            self.assertEqual(timed[name], samples[name], name)

    def test_resolved_limits_apply_to_reconstruction_delay_and_noise(self):
        window = (WINDOW, "25.062500", *AUTO)
        half = (*window, HOP, "12.593749")
        flags = (*self.grid, "--max-lag", 201, "--reference", self.reference,
                 "--reference-channel", 1, "--noise-range", "0:402", "--quiet")
        names = ("delay", "compare-frames", "band-audio", "residual-audio", "noise-profile")
        _, timed = self.export(names, *flags, *half)
        _, manual = self.export(names, *flags, "--window", 402, "--fft", 512, "--hop", 201)
        self.assertEqual(timed, manual)
        stft = self.plan(*window, HOP, "12.593750")["stft"]
        self.assertEqual(stft["hop"], 202)
        self.assertEqual(self.plan(*window, HOP, "25.125")["stft"]["hop"], 402)
        prior = self.root / "prior.csv"
        prior.write_bytes(b"preserve this table")
        for options in ((HOP, "12.593750", "--band-audio", "filtered.wav"),
                        ("--residual-audio", "removed.wav", HOP, "12.593750"),
                        (HOP, "25.156250"),
                        ("--delay", "lag.csv", "--max-lag", 202),
                        ("--reference", self.reference, "--compare-frames", "ref.csv", "--max-lag", 202),
                        ("--noise-range", "0:401", "--noise-profile", "noise.csv")):
            with self.subTest(options=options):
                self.invoke(*window, *options, "--features", prior, "--force", code=2)

    def test_invalid_syntax_exclusions_and_bounds_preserve_destinations(self):
        prior = self.root / "prior.csv"
        prior.write_bytes(b"previous table")
        bad = [AUTO, (*AUTO, HOP, 10), ("--fft", 512, *AUTO, WINDOW, 25),
               (WINDOW, 25, *AUTO, "--fft", 512), ("--fft", 512, WINDOW, 33),
               (WINDOW, "128.062500"), (*AUTO, WINDOW, "4096.0625"),
               (WINDOW, "0.937499"), (HOP, "0.031249"),
               ("--window", 400, WINDOW, 25), (WINDOW, 25, "--window", 400),
               ("--hop", 160, HOP, 10), (HOP, 10, "--hop", 160)]
        for name in (HOP, WINDOW):
            bad.extend(((name,), (name, 10, name, 10)))
            bad.extend((name, value) for value in ("", ".", "0", "-1", "+10", "1e1", "nan",
                                                   "inf", "10.0000000", "1.5.0", " 10", "10 ", "1,0"))
        for flags in bad:
            with self.subTest(options=flags):
                self.invoke("--features", prior, "--audio", "new.wav", "--force",
                            "--quiet", *flags, code=2)
        for flags in (AUTO, (WINDOW, 25, "--window", 400), (HOP, "10.0000001")):
            self.invoke("--inspect", *flags, code=2)
        valid = (WINDOW, 25, HOP, 10, *AUTO)
        self.invoke(*valid, "--features", prior, "--audio", "new.wav", code=1)
        self.invoke(*valid, "--audio", self.source, "--features", prior, "--force", code=1)
        self.invoke(*valid, "--features", prior, "--pitch", "./prior.csv", "--force", code=1)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
