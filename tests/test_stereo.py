"""Black-box stereo measurements checked against exact integer PCM sums."""

from fractions import Fraction
import math
from pathlib import Path
import random
import subprocess
import sys
import tempfile
import unittest

if __package__:
    from .test_cli import fmt, pcm, read_csv, wav
else:
    from test_cli import fmt, pcm, read_csv, wav


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
HEADER = ("frame,start_sample,time_s,valid_samples,left_rms,right_rms,mid_rms,"
          "side_rms,correlation,side_fraction").split(",")
OTHER = ("features", "peaks", "tracks", "spectrum", "pitch", "png", "plot")


def reference(pairs, bits):
    """Cancel the DC terms in arbitrary-precision integers before taking roots."""
    left, right = zip(*pairs)
    n = len(left)
    scale = 1 << (bits - 1)
    x, y = sum(left), sum(right)
    xx = sum(a * a for a in left)
    yy = sum(b * b for b in right)
    xy = sum(a * b for a, b in pairs)
    # Four times the mid and side energies, still in integer PCM units.
    mid = xx + yy + 2 * xy
    side = xx + yy - 2 * xy
    product = (n * xx - x * x) * (n * yy - y * y)
    norm = n * scale * scale
    return {
        "left_rms": math.sqrt(Fraction(xx, norm)),
        "right_rms": math.sqrt(Fraction(yy, norm)),
        "mid_rms": math.sqrt(Fraction(mid, 4 * norm)),
        "side_rms": math.sqrt(Fraction(side, 4 * norm)),
        "correlation": (n * xy - x * y) / math.sqrt(product) if product else None,
        "side_fraction": float(Fraction(side, mid + side)) if mid + side else None,
    }


class StereoTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="sweepglass stereo ")
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.source = self.root / "stereo signal.wav"

    def write(self, pairs, bits=16, rate=8000):
        interleaved = (sample for pair in pairs for sample in pair)
        self.source.write_bytes(wav(fmt(bits, 2, rate), pcm(interleaved, bits)))

    def invoke(self, *args, size=64, hop=None, code=0, source=None):
        cmd = [BINARY, source or self.source, "--fft", size, "--hop", hop or size, *args]
        result = subprocess.run(list(map(str, cmd)), cwd=self.root, capture_output=True,
                                text=True, timeout=20)
        self.assertEqual(result.returncode, code, f"{result.args!r}\n{result.stderr}")
        if code:
            self.assertTrue(result.stderr.strip())

    def export(self, *args, size=64, hop=None):
        with tempfile.TemporaryDirectory(dir=self.root) as folder:
            target = Path(folder) / "stereo.csv"
            self.invoke("--stereo", target, *args, size=size, hop=hop)
            header, rows = read_csv(target)
            self.assertEqual(header, HEADER)
            return rows, target.read_bytes()

    def check_frames(self, rows, pairs, *, bits=16, rate=8000, size=64, hop=None,
                     start=0, end=None):
        if end is None:
            end = len(pairs)
        starts = range(start, max(end - size + 1, start + 1), hop or size)
        self.assertEqual(len(rows), len(starts))
        for j, (row, pos) in enumerate(zip(rows, starts)):
            samples = pairs[pos:min(end, pos + size)]
            self.assertEqual([int(row[k]) for k in ("frame", "start_sample", "valid_samples")],
                             [j, pos, len(samples)])
            self.assertAlmostEqual(float(row["time_s"]), (pos + size / 2) / rate, delta=1e-11)
            for key, expected in reference(samples, bits).items():
                with self.subTest(frame=j, field=key):
                    if expected is None:
                        self.assertEqual(row[key], "")
                        continue
                    actual = float(row[key])
                    if key == "correlation":
                        self.assertTrue(-1 <= actual <= 1)
                        self.assertAlmostEqual(actual, expected, delta=1e-9)
                    else:
                        self.assertTrue(0 <= actual <= 1)
                        # A nonzero side fraction can be below 1e-18. An ordinary
                        # absolute tolerance would let a dropped signal pass.
                        self.assertTrue(math.isclose(actual, expected, rel_tol=2e-10, abs_tol=1e-30),
                                        f"{actual} != {expected}")

    def test_all_depths_with_overlap_and_tail(self):
        rng = random.Random(844)
        for bits in (8, 16, 24, 32):
            with self.subTest(bits=bits):
                s = 1 << (bits - 1)
                pairs = [(-s, s - 1), (s - 1, -s), (-1, 1), (0, 0)]
                pairs += [(rng.randrange(-s, s), rng.randrange(-s, s)) for _ in range(124)]
                self.write(pairs, bits, rate=44100)
                rows, _ = self.export(hop=17)
                self.check_frames(rows, pairs, bits=bits, rate=44100, hop=17)

    def test_cancellation_silence_constant_and_orthogonal_channels(self):
        wave_a = [12000, -12000, 12000, -12000] * 16
        wave_b = [12000, 12000, -12000, -12000] * 16
        pairs = ([(0, 0)] * 64 + [(x, x) for x in wave_a] + [(x, -x) for x in wave_a]
                 + list(zip(wave_a, wave_b)) + [(x, 0) for x in wave_a]
                 + [(0, y) for y in wave_b] + [(12000, -4000)] * 64
                 + [(1024, y) for y in wave_b] + [(4096, 4096)] * 64)
        self.write(pairs)
        rows, _ = self.export()
        self.check_frames(rows, pairs)
        self.assertEqual(rows[0]["side_fraction"], "")
        self.assertEqual([float(r["side_fraction"]) for r in rows[1:7]], [0, 1, .5, .5, .5, .8])
        self.assertEqual(float(rows[1]["side_rms"]), 0)
        self.assertEqual(float(rows[2]["mid_rms"]), 0)

    def test_large_dc_with_single_count_variations(self):
        # The sum-of-squares formula in floating point loses the variance
        # here. The exact integer oracle also retains the tiny side energy.
        high = (1 << 31) - 9
        pairs = [(high + i % 3, high + (i * 5 % 7)) for i in range(1024)]
        pairs += [(high + i % 2, -high - i % 2) for i in range(1024)]
        pairs += [(high, high + i % 2) for i in range(1024)]
        self.write(pairs, bits=32)
        rows, _ = self.export(size=1024)
        self.check_frames(rows, pairs, bits=32, size=1024)
        self.assertGreater(float(rows[0]["side_fraction"]), 0)
        self.assertEqual(rows[-1]["correlation"], "")

    def test_partial_selection_uses_only_real_samples(self):
        pairs = [(-32768, 32767)] * 10
        pairs += [(430 * i, 2000 - 135 * i) for i in range(17)]
        pairs += [(32767, 32767)] * 70
        self.write(pairs)
        for start, end, first, stop in [(".00118", ".003251", 10, 27),
                                        (".00125", ".001251", 10, 11)]:
            with self.subTest(first=first, stop=stop):
                rows, _ = self.export("--start-s", start, "--end-s", end, hop=7)
                self.check_frames(rows, pairs, start=first, end=stop, hop=7)
        short = pairs[10:27]
        self.write(short)
        rows, _ = self.export(hop=1)
        self.check_frames(rows, short, hop=1)

    def test_packed_24_bit_seek_spans_decoder_buffer(self):
        # Six-byte frames do not divide 64 KiB. Both the initial read
        # and each 10,923-sample hop require multiple decoder batches.
        size, hop = 16384, 10923
        rng = random.Random(797)
        pairs = [(rng.randrange(-8388608, 8388608), rng.randrange(-8388608, 8388608))
                 for _ in range(size + 2 * hop + 73)]
        self.write(pairs, bits=24)
        features = self.root / "features.csv"
        rows, _ = self.export("--start-s", ".0013", "--channel", "side",
                              "--features", features, size=size, hop=hop)
        self.check_frames(rows, pairs, bits=24, start=11, size=size, hop=hop)
        feature_rows = read_csv(features)[1]
        self.assertEqual(len(feature_rows), len(rows))
        for stereo, feature in zip(rows, feature_rows):
            self.assertEqual([stereo[k] for k in HEADER[:4]], [feature[k] for k in HEADER[:4]])
            self.assertAlmostEqual(float(stereo["side_rms"]), float(feature["rms"]), delta=1e-11)

    def test_channel_views_match_independent_mono_inputs(self):
        # Encode known integer mid and side waveforms as L=M+S, R=M-S.
        mid = [round(11000 * math.cos(math.tau * 9 * i / 256)) for i in range(640)]
        side = [round(6500 * math.sin(math.tau * 31 * i / 256)) for i in range(640)]
        pairs = [(m + s, m - s) for m, s in zip(mid, side)]
        self.write(pairs, rate=8192)
        stereo_rows, stereo_bytes = self.export(size=256, hop=73)
        self.check_frames(stereo_rows, pairs, size=256, hop=73, rate=8192)
        mono = self.root / "mono.wav"
        for view, samples in [("mix", mid), ("mid", mid), ("side", side),
                              (1, [a for a, _ in pairs]), (2, [b for _, b in pairs])]:
            with self.subTest(channel=view):
                mono.write_bytes(wav(fmt(rate=8192), pcm(samples)))
                args = ("--features", "f", "--spectrum", "s", "--pitch", "p", "--force")
                self.invoke(*args, source=mono, size=256, hop=73)
                expected = [(self.root / name).read_bytes() for name in ("f", "s", "p")]
                _, actual_stereo = self.export(*args, "--channel", view, size=256, hop=73)
                self.assertEqual(actual_stereo, stereo_bytes)
                self.assertEqual([(self.root / name).read_bytes() for name in ("f", "s", "p")],
                                 expected)

    def test_other_exports_unchanged_and_stereo_ignores_band(self):
        rng = random.Random(817)
        pairs = [(rng.randrange(-30000, 30001), rng.randrange(-30000, 30001))
                 for _ in range(300)]
        self.write(pairs)
        _, baseline = self.export(hop=23)
        targets = [self.root / f"out.{name}" for name in OTHER]
        args = [x for name, path in zip(OTHER, targets) for x in ("--" + name, path)]
        args.extend(["--min-hz", 390, "--max-hz", 2600, "--log-frequency", "--refine",
                     "--channel", 2, "--top", 3, "--max-width", 5, "--max-height", 9])
        self.invoke(*args, hop=23)
        before = [p.read_bytes() for p in targets]
        _, combined = self.export(*args, "--force", hop=23)
        self.assertEqual(combined, baseline)
        self.assertEqual([p.read_bytes() for p in targets], before)

    def test_exactly_two_channels_required(self):
        for channels in (1, 3):
            self.source.write_bytes(wav(fmt(channels=channels), pcm([8192] * 64 * channels)))
            for args in [("--stereo", "stereo.csv"), ("--channel", "mid", "--features", "f"),
                         ("--channel", "side", "--peaks", "p"), ("--channel", "side", "--inspect")]:
                with self.subTest(channels=channels, args=args):
                    self.invoke(*args, code=2)
                    self.assertEqual(list(self.root.iterdir()), [self.source])
            # The original mix mode still accepts other channel counts.
            with tempfile.TemporaryDirectory(dir=self.root) as folder:
                path = Path(folder) / "mix.csv"
                self.invoke("--channel", "mix", "--features", path)
                self.assertAlmostEqual(float(read_csv(path)[1][0]["rms"]), .25)

    def test_cli_errors_and_collisions(self):
        self.write([(1, -1)] * 64)
        for args in [("--stereo",), ("--stereo", "a", "--stereo", "b"),
                     ("--inspect", "--stereo", "a")]:
            with self.subTest(args=args):
                self.invoke(*args, code=2)
                self.assertEqual(list(self.root.iterdir()), [self.source])
        original = self.source.read_bytes()
        self.invoke("--force", "--stereo", self.source, code=1)
        self.assertEqual(self.source.read_bytes(), original)
        for name in OTHER:
            with self.subTest(name=name):
                self.invoke("--force", "--stereo", "same", "--" + name, "./same", code=1)
                self.assertEqual(list(self.root.iterdir()), [self.source])
        target = self.root / "prior.csv"
        target.write_bytes(b"previous results")
        self.invoke("--stereo", target, "--features", "new.csv", code=1)
        self.assertEqual(target.read_bytes(), b"previous results")
        self.assertFalse((self.root / "new.csv").exists())


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
