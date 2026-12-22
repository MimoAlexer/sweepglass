"""Standalone numerical checks of short Hann windows on longer DFT grids."""

import cmath
import csv
from functools import lru_cache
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


def table(path):
    with path.open(encoding="ascii", newline="") as stream:
        return list(csv.DictReader(stream))


@lru_cache(maxsize=None)
def roots(n):
    values = [cmath.exp(-1j * math.tau * j / n) for j in range(n)]
    values[::n // 4] = [1, -1j, -1, 1j]
    return values


def dft(samples, window, n):
    """Omit zero terms after real data and after the M-point window."""
    weighted = [x * w for x, w in zip(samples, window)]
    result = []
    for k in range(n // 2 + 1):
        terms = [x * roots(n)[(k * j) % n] for j, x in enumerate(weighted)]
        result.append(complex(math.fsum(v.real for v in terms), math.fsum(v.imag for v in terms)))
    return result


def multiplicity(k, n):
    return 1 if k in (0, n // 2) else 2


def inverse(samples, window, n, hop, bins):
    """Explicit forward and inverse sums with only the first M inverse samples."""
    m = len(window)
    audio, weight = [0.0] * len(samples), [0.0] * len(samples)
    for start in range(-((m - 1) // hop) * hop, len(samples), hop):
        frame = [samples[i] if 0 <= i < len(samples) else 0 for i in range(start, start + m)]
        spectrum = dft(frame, window, n)
        for j, w in enumerate(window):
            i = start + j
            if 0 <= i < len(samples):
                value = math.fsum(multiplicity(k, n) * (spectrum[k] * roots(n)[(-j * k) % n]).real
                                  for k in bins) / n
                audio[i] += value * w
                weight[i] += w * w
    return [v / w for v, w in zip(audio, weight)]


def pcm_codes(path, rate, count):
    with wave.open(str(path), "rb") as file:
        if file.getparams()[:4] != (1, 4, rate, count):
            raise AssertionError(file.getparams())
        return struct.unpack(f"<{count}i", file.readframes(count))


class WindowNumericTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="sweepglass padded ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def close(self, value, expected, tol=2e-13):
        self.assertTrue(math.isclose(float(value), expected, rel_tol=2e-10, abs_tol=tol),
                        (value, expected))

    def compare(self, left, right, m, n, *, hop=None, start=0, end=None, rate=8000,
                first=0, last=None, fractional=False):
        self.assertEqual(len(left), len(right))
        end = len(left) if end is None else end
        last = n // 2 if last is None else last
        full = first == 0 and last == n // 2
        step = rate / n
        bins = range(first, last + 1)
        source = self.root / "stereo.wav"
        with wave.open(str(source), "wb") as file:
            file.setparams((2, 2, rate, len(left), "NONE", "not compressed"))
            file.writeframes(b"".join(struct.pack("<hh", a, b) for a, b in zip(left, right)))
        names = ("spectrum", "features", "psd", "coherence", "audio", "band-audio")
        paths = {name: self.root / name for name in names}
        command = [BINARY, source, "--quiet", "--force", "--window", m, "--fft", n,
                   "--start-sample", start, "--end-sample", end, "--channel", 1]
        if hop is not None:
            command.extend(["--hop", hop])
        else:
            hop = m // 4
        if not full:
            margin = step / 4 if fractional else 0
            command.extend(["--min-hz", first * step - margin, "--max-hz", last * step + margin])
        for name, path in paths.items():
            command.extend(["--" + name, path])
        result = subprocess.run(list(map(str, command)), cwd=self.root, capture_output=True, timeout=30)
        self.assertEqual(result.returncode, 0, f"{result.args!r}\n{result.stderr!r}")
        spectrum, features, psd, coherence = [table(paths[name]) for name in names[:4]]
        a = [x / 32768 for x in left[start:end]]
        b = [x / 32768 for x in right[start:end]]
        window = [math.sin(math.pi * i / m)**2 for i in range(m)]
        starts = range(0, max(1, len(a) - m + 1), hop)
        count = len(starts)
        self.assertEqual(len(spectrum), count * len(bins))
        self.assertEqual(len(features), count)
        self.assertEqual([int(row["bin"]) for row in psd], list(bins))
        self.assertEqual([int(row["bin"]) for row in coherence], list(bins))

        gain = math.fsum(window)
        norm = math.fsum(w * w for w in window)
        transforms = []
        for frame, offset in enumerate(starts):
            x, y = a[offset:offset + m], b[offset:offset + m]
            l, r = dft(x, window, n), dft(y, window, n)
            transforms.append((l, r))
            feature = features[frame]
            self.assertEqual(int(feature["valid_samples"]), len(x))
            self.close(feature["rms"], math.sqrt(math.fsum(v * v for v in x) / len(x)))
            self.close(feature["peak"], max(map(abs, x)))
            center = (start + offset + m / 2) / rate
            batch = spectrum[frame * len(bins):(frame + 1) * len(bins)]
            for row in batch + [feature]:
                self.assertEqual((int(row["frame"]), int(row["start_sample"])), (frame, start + offset))
                self.close(row["time_s"], center)
            powers = []
            for k, row in zip(bins, batch):
                c = multiplicity(k, n)
                self.assertEqual(int(row["bin"]), k)
                self.close(row["frequency_hz"], k * step)
                self.close(row["amplitude"], c * abs(l[k]) / gain)
                power = c * abs(l[k])**2 / (n * norm)
                self.close(float(row["amplitude"])**2 * (2 / c) * m / (3 * n), power)
                powers.append(power)
            total = math.fsum(powers)
            self.close(feature["band_power"], total)
            if full:
                energy = math.fsum((v * w)**2 for v, w in zip(x, window)) / norm
                self.close(feature["band_power"], energy)
            if total > 1e-20:
                centroid = math.fsum(k * step * p for k, p in zip(bins, powers)) / total
                variance = math.fsum((k * step - centroid)**2 * p for k, p in zip(bins, powers)) / total
                self.close(feature["centroid_hz"], centroid, 1e-8)
                self.close(feature["bandwidth_hz"], math.sqrt(variance), 1e-8)

        for k, welch, pair in zip(bins, psd, coherence):
            c = multiplicity(k, n)
            factor = c / (rate * norm * count)
            p = factor * math.fsum(abs(l[k])**2 for l, _ in transforms)
            q = factor * math.fsum(abs(r[k])**2 for _, r in transforms)
            products = [l[k].conjugate() * r[k] for l, r in transforms]
            cross = factor * complex(math.fsum(z.real for z in products),
                                     math.fsum(z.imag for z in products))
            for row in (welch, pair):
                self.assertEqual(int(row["frames"]), count)
                self.close(row["frequency_hz"], k * step)
            self.close(welch["bin_width_hz"], step)
            self.close(welch["mean_power"], p * step)
            self.close(welch["psd_per_hz"], p, 2e-18)
            amplitudes = [c * abs(l[k]) / gain for l, _ in transforms]
            self.close(welch["max_amplitude"], max(amplitudes))
            best = int(welch["max_frame"])
            self.assertTrue(0 <= best < count)
            self.close(amplitudes[best], max(amplitudes))
            self.close(welch["max_time_s"], (start + starts[best] + m / 2) / rate)
            for key, expected in (("left_psd_per_hz", p), ("right_psd_per_hz", q),
                                  ("cross_real_per_hz", cross.real), ("cross_imag_per_hz", cross.imag)):
                self.close(pair[key], expected, 2e-18)
            if count == 1:
                self.assertEqual(pair["coherence"], "")
            if min(p, q) > 1e-20:
                if count > 1:
                    self.close(pair["coherence"], abs(cross)**2 / (p * q), 1e-8)
                if abs(cross) > 1e-20:
                    error = float(pair["phase_deg"]) - math.degrees(cmath.phase(cross))
                    self.assertAlmostEqual(math.remainder(error, 360), 0, delta=1e-6)
        self.close(math.fsum(float(row["mean_power"]) for row in psd),
                   math.fsum(float(row["band_power"]) for row in features) / count)

        raw = pcm_codes(paths["audio"], rate, len(a))
        self.assertEqual(raw, tuple(v << 16 for v in left[start:end]))
        rendered = pcm_codes(paths["band-audio"], rate, len(a))
        if full:
            self.assertEqual(paths["audio"].read_bytes(), paths["band-audio"].read_bytes())
        else:
            for i, (got, ideal) in enumerate(zip(rendered, inverse(a, window, n, hop, bins))):
                target = max(-(1 << 31), min((1 << 31) - 1, ideal * (1 << 31)))
                self.assertLessEqual(abs(got - target), 0.5002, (i, got, target))
        return spectrum, features, psd, coherence, rendered

    def test_default_hop_and_power_conservation_across_grids(self):
        rng = random.Random(714)
        a, b = [[rng.randrange(-29000, 29000) for _ in range(120)] for _ in range(2)]
        original = None
        for n in (16, 32, 64, 128):
            with self.subTest(fft=n):
                bins, frames, psd, _, audio = self.compare(a, b, 16, n, start=7, end=106, rate=44100)
                self.assertEqual(len(frames), 21)
                self.assertEqual(len(audio), 99)
                if original is None:
                    original = bins, frames, psd
                    continue
                ratio = n // 16
                for i, old in enumerate(original[0]):
                    frame, k = divmod(i, 9)
                    new = bins[frame * (n // 2 + 1) + k * ratio]
                    self.close(new["frequency_hz"], float(old["frequency_hz"]))
                    self.close(new["amplitude"], float(old["amplitude"]))
                for old, new in zip(original[1], frames):
                    self.close(new["band_power"], float(old["band_power"]))
                for old, new in zip(original[2], psd[::ratio]):
                    self.close(new["psd_per_hz"], float(old["psd_per_hz"]))

    def test_constant_and_nyquist_have_intermediate_hann_lobes(self):
        for cycle, k, neighbor in (([16384], 0, 1), ([16384, -16384], 32, 31)):
            with self.subTest(bin=k):
                x = cycle * 33
                rows, frames, _, _, _ = self.compare(x, [-v for v in x], 16, 64, hop=8)
                self.close(rows[k]["amplitude"], 0.5)
                self.assertGreater(float(rows[neighbor]["amplitude"]), 0.9)
                self.assertTrue(all(abs(float(row["band_power"]) - 0.25) < 1e-12 for row in frames))

    def test_tonal_phase_and_fractional_frequency_bounds(self):
        left = [20480, 0, -20480, 0] * 28
        right = [0, 8192, 0, -8192] * 28
        rows, _, _, pairs, _ = self.compare(left, right, 32, 128, hop=11, rate=48000,
                                            first=25, last=37, fractional=True)
        self.close(rows[7]["amplitude"], 0.625)
        self.close(pairs[7]["frequency_hz"], 12000)
        self.close(pairs[7]["phase_deg"], -90)
        self.close(pairs[7]["coherence"], 1)

    def test_short_crop_has_two_independent_padding_lengths(self):
        a = [32767] * 9 + [14500, -3100, 27, -6000, 14, 0, 7000] + [-32768] * 60
        b = list(reversed(a))
        for length in (1, 7):
            with self.subTest(samples=length):
                _, frames, _, _, rendered = self.compare(a, b, 32, 128, hop=13, start=9,
                                                        end=9 + length, first=12, last=31)
                self.assertEqual(len(frames), 1)
                self.assertEqual(int(frames[0]["valid_samples"]), length)
                self.close(frames[0]["time_s"], 25 / 8000)
                if length == 1:
                    self.close(frames[0]["band_power"], 0)
                    # The analyzer sees just w[0]=0. Synthesis also sees
                    # negative starts, retaining 20 conjugate pairs of 128.
                    self.assertEqual(rendered, ((a[9] << 16) * 40 // 128,))

    def test_ignored_spectral_tail_is_part_of_both_audio_exports(self):
        x = [0] * 44 + [22000, -16000, 1024, -309, 0, 8000]
        _, frames, psd, _, rendered = self.compare(x, x, 16, 64, hop=7, first=0, last=10)
        self.assertEqual(len(frames), 5)
        self.assertTrue(all(float(row["band_power"]) == 0 for row in frames))
        self.assertTrue(all(float(row["mean_power"]) == 0 for row in psd))
        self.assertTrue(any(rendered[-6:]))

    def test_random_inverse_with_dc_nyquist_and_narrow_masks(self):
        rng = random.Random(388)
        a, b = [[rng.randrange(-24000, 24000) for _ in range(123)] for _ in range(2)]
        for m, n, hop, first, last in ((16, 64, 7, 0, 0), (16, 32, 8, 16, 16),
                                       (32, 128, 15, 7, 19), (32, 64, 9, 21, 32),
                                       (18, 32, 7, 0, 0), (30, 32, 15, 16, 16),
                                       (50, 128, 21, 7, 19), (62, 64, 11, 1, 32)):
            with self.subTest(window=m, fft=n, hop=hop, first=first):
                self.compare(a, b, m, n, hop=hop, first=first, last=last,
                             start=17, end=104, rate=44100)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
