"""Independent frame-level feature checks through the distributed CLI."""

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
HEADER = ("frame,start_sample,time_s,valid_samples,rms,peak,band_power,"
          "centroid_hz,bandwidth_hz,rolloff_hz,flatness").split(",")
SIZE = 32
RATE = 8000
SCALE = 32768


def direct_power(samples, bins):
    """One-sided power from a direct DFT, independent of the amplitude CSV."""
    window = [math.sin(math.pi * n / SIZE) ** 2 for n in range(SIZE)]
    weighted = [x * w for x, w in zip(samples, window)]  # omitted terms are zero
    norm = math.fsum(w * w for w in window)
    energy = math.fsum(x * x for x in weighted) / norm
    powers = []
    for k in bins:
        angles = [math.tau * k * n / SIZE for n in range(len(weighted))]
        re = math.fsum(x * math.cos(a) for x, a in zip(weighted, angles))
        im = math.fsum(x * math.sin(a) for x, a in zip(weighted, angles))
        weight = 1 if k in (0, SIZE // 2) else 2
        powers.append(weight * (re * re + im * im) / (SIZE * norm))
    return powers, energy


def descriptors(powers, frequencies):
    total = math.fsum(powers)
    center = math.fsum(p * f for p, f in zip(powers, frequencies)) / total
    variance = math.fsum(p * (f - center) ** 2 for p, f in zip(powers, frequencies)) / total
    index = next(i for i in range(len(powers)) if math.fsum(powers[:i + 1]) >= .85 * total)
    flatness = (math.exp(math.fsum(map(math.log, powers)) / len(powers))
                * len(powers) / total) if all(powers) else 0
    return center, math.sqrt(variance), frequencies[index], flatness


class FeatureTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="sweepglass features ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "input.wav"
        self.out = self.root / "features.csv"
        self.peaks = self.root / "peaks.csv"
        self.spectrum = self.root / "spectrum.csv"
        self.image = self.root / "heatmap.png"

    def write(self, samples, *, channels=1, bits=16, rate=RATE):
        self.source.write_bytes(wav(fmt(bits, channels, rate), pcm(samples, bits)))

    def invoke(self, *args, code=0):
        command = [BINARY, self.source, "--quiet", "--fft", SIZE, *args]
        result = subprocess.run(list(map(str, command)), cwd=self.root, timeout=20,
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, code, f"{result.args!r}\n{result.stderr}")
        self.assertEqual(result.stdout, "")
        self.assertEqual(bool(result.stderr), bool(code), result.stderr)

    def export(self, *args):
        self.invoke("--features", self.out, *args)
        header, rows = read_csv(self.out)
        self.assertEqual(header, HEADER)
        for row in rows:
            self.assertEqual(list(row), HEADER)
            self.assertNotIn(None, row.values())
        return rows

    def close(self, actual, expected, *, absolute=1e-28):
        self.assertTrue(math.isclose(float(actual), expected, rel_tol=1e-10,
                                     abs_tol=absolute), (actual, expected))

    def check_frame(self, row, samples, frame=0, start=0, bins=None, rate=RATE):
        self.assertEqual(int(row["frame"]), frame)
        self.assertEqual(int(row["start_sample"]), start)
        self.assertEqual(int(row["valid_samples"]), len(samples))
        self.close(row["time_s"], (start + SIZE / 2) / rate)
        self.close(row["rms"], math.sqrt(math.fsum(x * x for x in samples) / len(samples)))
        self.close(row["peak"], max(map(abs, samples)))
        full = bins is None
        if full:
            bins = range(SIZE // 2 + 1)
        powers, energy = direct_power(samples, bins)
        total = math.fsum(powers)
        self.close(row["band_power"], total)
        if full:
            self.close(row["band_power"], energy)
        if total == 0:
            self.assertEqual([row[key] for key in HEADER[-4:]], [""] * 4)
            return
        frequencies = [k * rate / SIZE for k in bins]
        expected = descriptors(powers, frequencies)
        for key, value in zip(HEADER[-4:], expected):
            self.close(row[key], value, absolute=1e-9)
        self.assertGreaterEqual(float(row["flatness"]), 0)
        self.assertLessEqual(float(row["flatness"]), 1 + 1e-12)

    def test_standalone_silent_frames_keep_blank_descriptors(self):
        self.write([0] * 64)
        rows = self.export("--hop", 16)
        self.assertEqual(set(self.root.iterdir()), {self.source, self.out})
        self.assertEqual(len(rows), 3)
        for j, row in enumerate(rows):
            self.check_frame(row, [0.0] * SIZE, j, 16 * j)

    def test_overlapping_stereo_frames_and_absolute_times(self):
        rng = random.Random(502)
        left = [rng.randrange(-SCALE, SCALE) for _ in range(90)]
        right = [rng.randrange(-SCALE, SCALE) for _ in left]
        self.write([s for pair in zip(left, right) for s in pair], channels=2)
        mean = [(l + r) / 2 for l, r in zip(left, right)]
        for channel, samples in (("mix", mean), (1, left), (2, right)):
            with self.subTest(channel=channel):
                rows = self.export("--channel", channel, "--hop", 7, "--force",
                                   "--start-s", ".001", "--end-s", ".0095")
                starts = range(8, 76 - SIZE + 1, 7)
                self.assertEqual(len(rows), len(starts))
                for j, (start, row) in enumerate(zip(starts, rows)):
                    frame = [s / SCALE for s in samples[start:start + SIZE]]
                    self.check_frame(row, frame, j, start)

    def test_short_selection_excludes_padding_from_time_domain(self):
        short = [-8500, 1200, -370, 530, 85, 160, -94]
        self.write([32767] * 11 + short + [-32768] * 48, rate=1000)
        rows = self.export("--start-s", ".010125", "--end-s", ".017125")
        self.assertEqual(len(rows), 1)
        self.check_frame(rows[0], [s / SCALE for s in short], start=11, rate=1000)
        self.assertEqual(int(rows[0]["valid_samples"]), 7)

    def test_selected_band_changes_only_spectral_fields(self):
        rng = random.Random(404)
        samples = [rng.randrange(-SCALE, SCALE) for _ in range(SIZE)]
        self.write(samples)
        full, = self.export()
        band, = self.export("--force", "--min-hz", 501, "--max-hz", 2749,
                            "--spectrum", self.spectrum)
        self.assertEqual([band[key] for key in HEADER[:6]], [full[key] for key in HEADER[:6]])
        self.assertLess(float(band["band_power"]), float(full["band_power"]))
        self.check_frame(band, [s / SCALE for s in samples], bins=range(3, 11))
        _, rows = read_csv(self.spectrum)
        self.assertEqual([int(r["bin"]) for r in rows], list(range(3, 11)))
        self.close(band["band_power"], math.fsum(float(r["amplitude"]) ** 2 / 3 for r in rows))

    def test_single_bin_interior_and_both_endpoints(self):
        # A centered impulse gives equal DFT magnitudes, but the single-sided
        # spectrum doubles only the interior amplitudes.
        samples = [0] * SIZE
        samples[SIZE // 2] = -24576
        self.write(samples)
        for k in (0, 5, 16):
            with self.subTest(bin=k):
                hz = k * RATE // SIZE
                row, = self.export("--force", "--min-hz", hz, "--max-hz", hz,
                                   "--spectrum", self.spectrum)
                self.check_frame(row, [s / SCALE for s in samples], bins=[k])
                raw, = read_csv(self.spectrum)[1]
                factor = 2 if k in (0, SIZE // 2) else 1
                self.close(row["band_power"], factor * float(raw["amplitude"]) ** 2 / 3)
                self.close(row["flatness"], 1.0)
                self.close(row["bandwidth_hz"], 0.0, absolute=1e-9)

    def test_flatness_uses_measured_powers_including_any_exact_zeros(self):
        self.write([SCALE // 4] * SIZE)
        row, = self.export("--spectrum", self.spectrum)
        _, raw = read_csv(self.spectrum)
        # A constant tone is sparse. Do not assume which bins round to zero on
        # this FFT or platform. Use the actual measured powers for this check.
        powers = [float(r["amplitude"]) ** 2 *
                  (2 if int(r["bin"]) in (0, SIZE // 2) else 1) / 3 for r in raw]
        self.close(row["band_power"], .25 ** 2)
        if all(powers):
            geometric = math.prod(p ** (1 / len(powers)) for p in powers)
            self.close(row["flatness"], geometric / (math.fsum(powers) / len(powers)),
                       absolute=0.0)
        else:
            self.assertEqual(float(row["flatness"]), 0.0)

    def test_tiny_nonzero_impulse_and_silence_in_one_export(self):
        tiny = [0] * SIZE
        tiny[SIZE // 2] = 1
        self.write(tiny + [0] * SIZE, bits=32)
        first, second = self.export("--hop", SIZE, "--floor-db", -1,
                                    "--peaks", self.peaks)
        self.check_frame(first, [x / (1 << 31) for x in tiny])
        self.assertEqual(float(first["rolloff_hz"]), 3500.0)
        self.assertGreater(float(first["band_power"]), 0.0)
        self.check_frame(second, [0.0] * SIZE, 1, SIZE)
        self.assertEqual(read_csv(self.peaks)[1], [])

    def test_feature_rows_ignore_peak_and_image_controls(self):
        rng = random.Random(791)
        samples = [rng.randrange(-2048, 2048) for _ in range(96)]
        self.write(samples)
        first = self.export("--peaks", self.peaks, "--top", 5, "--floor-db", -100)
        self.assertTrue(read_csv(self.peaks)[1])
        second = self.export("--peaks", self.peaks, "--top", 1, "--floor-db", -1,
                             "--force", "--refine", "--png", self.image,
                             "--plot", self.root / "view.svg", "--spectrum", self.spectrum,
                             "--max-width", 1, "--max-height", 1, "--log-frequency")
        self.assertEqual(read_csv(self.peaks)[1], [])
        self.assertEqual(first, second)
        self.assertEqual(len(first), 9)
        self.assertEqual(len(read_csv(self.spectrum)[1]), 9 * 17)

    def test_argument_and_alias_errors_leave_files_intact(self):
        self.write([0] * SIZE)
        original = self.source.read_bytes()
        for args in (("--features",), ("--features", self.out, "--features", self.peaks)):
            self.invoke(*args, code=2)
        self.invoke("--features", self.source, "--force", code=1)
        self.assertEqual(self.source.read_bytes(), original)
        for flag in ("--png", "--plot", "--peaks", "--spectrum"):
            with self.subTest(flag=flag):
                self.invoke("--features", self.out, flag, "./features.csv", "--force", code=1)
                self.assertEqual(set(self.root.iterdir()), {self.source})
        self.out.write_bytes(b"old export")
        self.invoke("--features", self.out, code=1)
        self.assertEqual(self.out.read_bytes(), b"old export")
        self.export("--force")


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
