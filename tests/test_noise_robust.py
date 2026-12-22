"""Independent median-of-means, raw DFT and overlap-add checks for noise profiles."""

import csv
import io
import math
from pathlib import Path
import random
from statistics import fmean, median
import struct
import subprocess
import sys
import tempfile
import unittest
import wave


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
RATE = 8192


def impulses(levels):
    # With a 16-sample Hann at hop 8, each frame sees one centered impulse.
    return [0] * 8 + [s for level in levels for s in [level] + [0] * 7]


def block_median(values):
    count = min(len(values), 31)
    q, r = divmod(len(values), count)
    cuts = [i * q + min(i, r) for i in range(count + 1)]
    return median(fmean(values[a:b]) for a, b in zip(cuts, cuts[1:]))


def direct(noise, target, m, n, hop, bins, reduction, factor):
    w = [math.sin(math.pi * j / m) ** 2 for j in range(m)]
    roots = [complex(math.cos(math.tau * j / n), -math.sin(math.tau * j / n))
             for j in range(n)]
    roots[::n // 4] = [1, -1j, -1, 1j]

    def dft(x, start):
        # Work in PCM16 codes, so division by full scale occurs only in the profile.
        signal = [v * x[start + j] if 0 <= start + j < len(x) else 0 for j, v in enumerate(w)]
        values = {}
        for k in bins:
            terms = [s * roots[(k * j) % n] for j, s in enumerate(signal)]
            values[k] = complex(math.fsum(t.real for t in terms), math.fsum(t.imag for t in terms))
        return values

    reference = [dft(noise, i) for i in range(0, len(noise) - m + 1, hop)]
    powers = {k: [abs(frame[k]) ** 2 for frame in reference] for k in bins}
    copies = {k: 1 if k in (0, n // 2) else 2 for k in bins}
    scale = n * math.fsum(v * v for v in w) * 32768**2
    robust = {k: block_median(powers[k]) for k in bins}
    profiles = {
        "mean": [copies[k] * fmean(powers[k]) / scale for k in bins],
        "robust": [copies[k] * robust[k] / scale for k in bins],
    }

    low = 10 ** (-reduction / 20)
    x, weights = [0.] * len(target), [0.] * len(target)
    for start in range(-((m - 1) // hop) * hop, len(target), hop):
        filtered = {}
        for k, c in dft(target, start).items():
            retained = abs(c)**2 - factor * robust[k]
            amplitude = max(low * abs(c), math.sqrt(max(0., retained)))
            filtered[k] = c * (amplitude / abs(c)) if c else 0j
        for j, v in enumerate(w):
            t = start + j
            if 0 <= t < len(target):
                value = math.fsum(copies[k] * (filtered[k] * roots[(-k * j) % n]).real
                                  for k in bins) / n
                x[t] += value * v
                weights[t] += v * v
    return profiles, [a * 65536 / b for a, b in zip(x, weights)]


def quantize(value):
    magnitude = math.floor(abs(value) + .5)
    return min(2**31 - 1, max(-2**31, magnitude if value >= 0 else -magnitude))


class RobustTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="sweepglass robust ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def write(self, name, data, channels=1):
        path = self.root / name
        with wave.open(str(path), "wb") as file:
            file.setparams((channels, 2, RATE, len(data) // channels, "NONE", "not compressed"))
            file.writeframes(struct.pack(f"<{len(data)}h", *data))
        return path

    def compare(self, noise, target, *, m=16, n=32, hop=8, band=None, reduction=18, factor=1):
        first = 7
        prefix = [32000] * first + noise + [-31000] * 17
        source = self.write("recording.wav", prefix + target + [32767] * 11)
        start = len(prefix)
        grid = ["--fft", n, "--window", m, "--hop", hop, "--start-sample", start,
                "--end-sample", start + len(target)]
        if band is not None:
            grid += ["--min-hz", band[0] * RATE / n, "--max-hz", band[1] * RATE / n]
        bins = range(band[0], band[1] + 1) if band else range(n // 2 + 1)
        original = ("--noise-range", f"{first}:{first + len(noise)}")
        table, audio = self.root / "power.csv", self.root / "clip.wav"

        def run(*args):
            synth = ("--noise-factor", factor, "--reduction-db", reduction) if "--band-audio" in args else ()
            cmd = [BINARY, source, "--quiet", "--force", *grid, *synth, *args]
            proc = subprocess.run(list(map(str, cmd)), cwd=self.root, capture_output=True, timeout=15)
            self.assertEqual(proc.returncode, 0, f"{proc.args!r}\n{proc.stderr!r}")

        profiles, expected = direct(noise, target, m, n, hop, bins, reduction, factor)
        outputs = ("--noise-profile", table, "--band-audio", audio)
        run(*original, *outputs)
        baseline = table.read_bytes(), audio.read_bytes()
        results = {}
        for method, field in (("mean", "mean_power"), ("robust", "median_block_power")):
            run(*original, *outputs, "--noise-estimator", method)
            row_data = table.read_bytes()
            if method == "mean":
                self.assertEqual((row_data, audio.read_bytes()), baseline)
            reader = csv.DictReader(io.StringIO(row_data.decode("ascii")))
            self.assertEqual(reader.fieldnames, ["bin", "frequency_hz", field, "rms", "rms_dbfs"])
            rows = list(reader)
            self.assertEqual([int(row["bin"]) for row in rows], list(bins))
            for row, k, power in zip(rows, bins, profiles[method]):
                self.assertEqual(float(row["frequency_hz"]), k * RATE / n)
                for key, value in ((field, power), ("rms", math.sqrt(power)),
                                   ("rms_dbfs", 10 * math.log10(power) if power else -math.inf)):
                    self.assertTrue(math.isclose(float(row[key]), value, rel_tol=1e-10,
                                                 abs_tol=2e-14), (method, k, key, row[key], value))
            with wave.open(str(audio), "rb") as wav:
                self.assertEqual(wav.getparams()[:4], (1, 4, RATE, len(target)))
                codes = struct.unpack(f"<{len(target)}i", wav.readframes(len(target)))
            results[method] = ([float(row[field]) for row in rows], codes)

        for i, (actual, value) in enumerate(zip(results["robust"][1], expected)):
            if actual != quantize(value):
                self.assertLessEqual(abs(actual - value), .50005, (i, actual, value))

        # External whole-file, and a separate external channel and range.
        reference = self.write("noise.wav", noise)
        external = ("--noise-file", reference, "--noise-estimator", "robust")
        robust_audio = audio.read_bytes()
        run(*external, "--band-audio", audio)
        self.assertEqual(audio.read_bytes(), robust_audio)
        padded = [30000] * 19 + noise + [-30000] * 9
        stereo = self.write("stereo.wav", [v for s in padded for v in (17000, s)], 2)
        run("--noise-file", stereo, "--noise-channel", 2, "--noise-range", f"19:{19 + len(noise)}",
            "--noise-estimator", "robust", "--noise-profile", table)
        self.assertEqual(table.read_bytes(), row_data)
        return results

    def test_single_odd_and_even_frames_use_power_median(self):
        for levels, median_power in (([5200], 5200**2), ([1800, 30722, 2300], 2300**2),
                                     ([19000, 1200, 2600, 65], (1200**2 + 2600**2) / 2)):
            with self.subTest(frames=len(levels)):
                results = self.compare(impulses(levels), [16000])
                profile, codes = results["robust"]
                self.assertAlmostEqual(profile[0], median_power / (32 * 6 * 32768**2), delta=1e-16)
                self.assertEqual(codes, (quantize(65536 * math.sqrt(16000**2 - median_power)),))

    def test_first_remainder_blocks_are_longer(self):
        # 77 frames split into 15 triples then 16 pairs. With increasing
        # levels, block 16 contains zero-based frames 45 and 46.
        levels = [450 + 73 * i for i in range(77)]
        profile, codes = self.compare(impulses(levels), [-16000])["robust"]
        known = (levels[45]**2 + levels[46]**2) / 2
        self.assertAlmostEqual(profile[1], 2 * known / (32 * 6 * 32768**2), delta=1e-16)
        self.assertEqual(codes, (quantize(-65536 * math.sqrt(16000**2 - known)),))

    def test_transient_outlier_does_not_change_stationary_median(self):
        levels = [2400] * 93
        target = [12000, -7900, 6000, -12750, 3200] * 5
        before = self.compare(impulses(levels), target)
        levels[30] = 32767
        after = self.compare(impulses(levels), target)
        self.assertEqual(before["robust"], after["robust"])
        self.assertGreater(after["mean"][0][0], before["mean"][0][0] * 2)
        self.assertNotEqual(after["mean"][1], before["mean"][1])

    def test_random_non_dividing_hops_padding_and_per_bin_medians(self):
        rng = random.Random(492017)
        for frames, m, n, hop, band in (
            (8, 16, 16, 5, None), (31, 16, 32, 7, (2, 12)),
            (32, 32, 64, 13, None), (47, 32, 64, 11, (0, 10)),
            (62, 16, 32, 3, (9, 16)), (97, 16, 64, 5, None),
        ):
            with self.subTest(frames=frames, window=m, fft=n, band=band):
                noise = [rng.randrange(-6300, 6300) for _ in range(m + (frames - 1) * hop)]
                # These loud samples cannot contribute to any complete frame.
                noise.extend([32767] * (hop - 1))
                target = [rng.randrange(-21000, 21000) for _ in range(43)]
                self.compare(noise, target, m=m, n=n, hop=hop, band=band, reduction=13, factor=.82)

    def test_zero_median_leaves_target_unchanged(self):
        target = [14000, -8192, 2, 0, -24000, 12345]
        results = self.compare(impulses([0, 0, 32000, 0, 0]), target)
        self.assertEqual(results["robust"], ([0.] * 17, tuple(v << 16 for v in target)))
        self.assertNotEqual(results["mean"][1], results["robust"][1])


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
