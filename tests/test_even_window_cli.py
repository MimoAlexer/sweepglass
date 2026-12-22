"""Even Hann lengths in the public CLI, with independent signal and delay fixtures."""

import csv
import json
import math
from pathlib import Path
import random
import struct
import subprocess
import sys
import tempfile
import unittest
import wave


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
START, COUNT, RATE, TONE = 29, 6587, 16000, 500
PEERS = ("png", "plot", "peaks", "tracks", "features", "spectrum", "psd", "pitch",
         "events", "labels", "stereo", "coherence", "channel-stats", "waveform",
         "envelope", "delay", "bands", "band-plot", "flux", "onsets", "onset-labels",
         "harmonics", "notes", "note-labels", "midi", "cues", "audio", "aligned-audio",
         "noise-profile", "band-audio", "residual-audio", "float-audio", "matrix", "complex-matrix", "npz",
         "compare", "compare-frames", "pair-audio", "difference-audio", "compare-summary",
         "error-ranges", "error-labels", "loudness", "loudness-history", "loudness-plot", "true-peaks",
         "normalized-audio", "mel", "mfcc", "mel-png", "mel-plot", "mfcc-deltas", "features-npz",
         "chroma", "chroma-png", "chroma-plot", "triads", "chords", "chord-labels")


def recording(path, lag, noisy=False):
    # Keep the pitch fixture realistic without obscuring the sinusoid.
    rng = random.Random(741)
    left = [rng.randint(-12000, 12000) if noisy else
            round(13000 * math.sin(math.tau * TONE * i / RATE)) + rng.randint(-32, 32)
            for i in range(START + COUNT)]
    with wave.open(str(path), "wb") as wav:
        wav.setparams((2, 2, RATE, 0, "NONE", "not compressed"))
        wav.writeframes(b"".join(struct.pack("<hh", x, left[i - lag] if i >= lag else 0)
                                 for i, x in enumerate(left)))
    return left


def rows(data):
    return list(csv.DictReader(data.decode("ascii").splitlines()))


class EvenWindowCliTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="private even window ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "signal.wav"
        self.left = recording(self.source, 3)
        self.reference = self.root / "reference.wav"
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

    def test_window_geometry_and_integer_default_hop(self):
        for m, n in ((18, 32), (22, 32), (192, 256), (400, 512), (402, 512),
                     (406, 512), (510, 512), (1022, 1024), (65534, 65536)):
            with self.subTest(window=m, fft=n):
                plan = self.plan("--window", m, "--fft", n)
                stft = plan["stft"]
                hop = m // 4
                frames = 1 + max(0, COUNT - m) // hop
                self.assertEqual(stft["hop"], hop)
                self.assertEqual(stft["window_samples"], m)
                self.assertEqual(stft["fft"], n)
                self.assertEqual(stft["frames"], frames)
                self.assertEqual(stft["bins"], n // 2 + 1)
                self.assertEqual(stft["bin_hz"], RATE / n)
                self.assertEqual(stft["zero_padding_per_frame"], n - m)
                self.assertEqual(stft["padded_samples"], max(0, m - COUNT))
                self.assertEqual(stft["ignored_tail_samples"], max(0, COUNT - m) % hop)
                self.assertAlmostEqual(stft["first_center_s"], (START + m // 2) / RATE)
                self.assertAlmostEqual(stft["last_center_s"], (START + m // 2 + (frames-1)*hop) / RATE)
                self.assertEqual(plan["csv"]["feature_rows"], frames)

    def test_pitch_phase_delay_and_real_samples_across_frames(self):
        for m, h in ((400, 100), (402, 101), (510, 127)):
            with self.subTest(window=m, hop=h):
                # Limit the tone search to half its 16-sample polarity ambiguity.
                args = (*self.grid, "--window", m, "--hop", h, "--pitch-low", 300,
                        "--pitch-high", 700, "--max-lag", 8, "--reference", self.reference,
                        "--reference-channel", 1, "--min-hz", 250, "--max-hz", 750, "--quiet")
                fixed = ("pitch", "delay", "compare-frames", "stereo")
                _, data = self.export((*fixed, "features", "peaks"), *args, "--fft", 512,
                                      "--phase", "--refine", "--top", 1, "--floor-db", -30)
                _, padded = self.export(fixed, *args, "--fft", 1024)
                for name in fixed:
                    self.assertEqual(data[name], padded[name], name)
                starts = list(range(START, START + COUNT - m + 1, h))
                for name, raw in data.items():
                    table = rows(raw)
                    self.assertEqual([int(r["start_sample"]) for r in table], starts, name)
                    for i, r in enumerate(table):
                        self.assertEqual(int(r["frame"]), i)
                        self.assertAlmostEqual(float(r["time_s"]), (starts[i] + m // 2) / RATE)
                for r in rows(data["pitch"]):
                    self.assertAlmostEqual(float(r["pitch_hz"]), TONE, delta=1.0)
                    self.assertGreater(float(r["clarity"]), .98)
                for r in rows(data["delay"]):
                    self.assertEqual(int(r["lag_samples"]), 3)
                    self.assertGreater(float(r["correlation"]), .94)
                for r in rows(data["compare-frames"]):
                    self.assertEqual(float(r["difference_rms"]), 0)
                for i, r in enumerate(rows(data["peaks"])):
                    self.assertEqual(int(r["bin"]), 16)
                    self.assertAlmostEqual(float(r["estimated_hz"]), TONE, delta=.25)
                    self.assertTrue(-math.pi < float(r["phase_rad"]) <= math.pi)
                    if i == 0:
                        self.assertEqual(r["instant_hz"], "")
                    else:
                        self.assertAlmostEqual(float(r["instant_hz"]), TONE, delta=.05)
                for start, r in zip(starts, rows(data["features"])):
                    self.assertEqual(int(r["valid_samples"]), m)
                    rms = math.sqrt(sum(x*x for x in self.left[start:start+m]) / m) / 32768
                    self.assertAlmostEqual(float(r["rms"]), rms, places=9)

    def test_wide_lag_and_reversed_pair(self):
        recording(self.source, 91, noisy=True)
        for pair, expected in (("1,2", 91), ("2,1", -91)):
            _, data = self.export(("delay",), *self.grid, "--pair", pair, "--fft", 512,
                                  "--window", 402, "--hop", 133, "--max-lag", 201)
            table = rows(data["delay"])
            self.assertEqual(len(table), 1 + (COUNT - 402) // 133)
            for r in table:
                self.assertEqual(int(r["lag_samples"]), expected)
                # Full-frame normalization includes energy outside the overlap.
                self.assertGreater(float(r["correlation"]), .6)
                self.assertEqual(int(r["max_lag"]), 201)

    def test_synthesis_and_noise_at_exact_half_window_hop(self):
        args = (*self.grid, "--fft", 512, "--window", 402, "--hop", 201)
        _, plain = self.export(("audio", "band-audio", "residual-audio"), *args)
        _, profiled = self.export((*plain, "noise-profile"), *args,
                                  "--noise-range", "0:402", "--reduction-db", 0)
        self.assertEqual(len(rows(profiled["noise-profile"])), 257)
        self.assertEqual(plain["audio"], plain["band-audio"])
        self.assertEqual(plain["residual-audio"][44:], bytes(4 * COUNT))
        for key in plain:
            self.assertEqual(plain[key], profiled[key], key)

    def test_all_exports_match_explicit_default_and_isolated_runs(self):
        m = 402
        grid = (*self.grid, "--window", m, "--fft", 512, "--min-hz", 250, "--max-hz", 1750)
        args = (*grid, "--summary", "--loudness-mode", "program", "--loudness-range",
                "--target-lufs", -23, "--noise-range", "0:1200", "--noise-estimator", "robust",
                "--reference", self.reference, "--reference-channel", 2, "--check-error", .001,
                "--error-gap", 2, "--embed-cues", "errors", "--mark-errors",
                "--max-width", 6, "--max-height", 12, "--columns", 16, "--fundamental-hz", 500,
                "--refine", "--phase", "--reassign", "--log-frequency", "--reassign-image",
                "--overlay-tracks", 2, "--floor-db", -30, "--top", 2)
        summary, automatic = self.export(PEERS, *args, code=3)
        explicit, manual = self.export(PEERS, *args, "--hop", m // 4, code=3)
        self.assertEqual(summary, explicit)
        self.assertEqual(json.loads(summary)["stft"]["hop"], m // 4)
        for name in PEERS:
            self.assertEqual(automatic[name], manual[name], name)
        _, isolated = self.export(("pitch", "features", "delay", "psd", "coherence",
                                   "stereo", "harmonics"), *grid, "--fundamental-hz", 500)
        for name in isolated:
            self.assertEqual(automatic[name], isolated[name], name)

    def test_invalid_sizes_and_window_limited_controls_preserve_existing_files(self):
        prior = self.root / "prior.csv"
        prior.write_bytes(b"previous run")
        grid = ("--fft", 512, "--window", 402)
        bad = [("--fft", 512, "--window", value) for value in (14, 17, 399, 401, 511, 514)]
        bad.extend((("--fft", 400, "--window", 400), ("--fft", 65536, "--window", 65535),
                    (*grid, "--hop", 403), (*grid, "--hop", 202, "--band-audio", "out.wav"),
                    (*grid, "--hop", 202, "--residual-audio", "out.wav"),
                    (*grid, "--max-lag", 202, "--delay", "lag.csv"),
                    (*grid, "--max-lag", 202, "--reference", self.reference,
                     "--compare-frames", "ref.csv"),
                    (*grid, "--noise-range", "0:401", "--noise-profile", "noise.csv"),
                    (*grid, "--pitch-low", 70, "--pitch", "pitch.csv")))
        for options in bad:
            with self.subTest(options=options):
                self.invoke(*options, "--features", prior, "--force", "--quiet", code=2)
        _, data = self.export(("features",), *grid, "--hop", 402)
        self.assertEqual(len(rows(data["features"])), (START + COUNT) // 402)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
