"""Exercise arbitrary even Hann lengths by direct quadrature and Parseval."""

import ast
import math
from pathlib import Path
import random
import struct
import subprocess
import sys
import tempfile
import unittest

if __package__:
    from .test_loudness_oracle import wav
    from .test_mel_oracle import filters
    from .test_window_numeric import dft, table
else:
    from test_loudness_oracle import wav
    from test_mel_oracle import filters
    from test_window_numeric import dft, table


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
POSITION = ["reassigned_offset_samples", "reassigned_time_s", "reassigned_hz"]


def signal_data(length):
    """Preserve measurable power at DC, Nyquist and between the two."""
    rng = random.Random(407)
    return [.11 + .075*(-1)**j + .45*math.sin(.32*j + .0009*j*j)
            + rng.uniform(-.1, .1) for j in range(length)]


class EvenHannTests(unittest.TestCase):
    def close(self, actual, expected, absolute=1e-13):
        self.assertTrue(math.isclose(float(actual), expected, rel_tol=2e-10, abs_tol=absolute),
                        (actual, expected))

    def check(self, x, m, n, hop, rate=11003, band=None):
        temp = tempfile.TemporaryDirectory(prefix="sweepglass even hann ")
        self.addCleanup(temp.cleanup)
        path = Path(temp.name)
        start = 43
        # Strong samples beyond both crop edges should never enter a window.
        source = [.95]*start + x + [-.91]*m
        (path / "x.wav").write_bytes(wav([source, [-v for v in source]], rate, True))
        first, last = band or (0, n//2)
        bins = range(first, last + 1)
        starts = range(0, max(1, len(x) - m + 1), hop)
        hz = rate / n
        triangles = list(filters(rate, n, first, last, 7))
        args = [BINARY, "x.wav", "--allow-float", "--channel", "side", "--quiet",
                "--start-sample", start, "--end-sample", start + len(x),
                "--window", m, "--fft", n, "--hop", hop,
                "--spectrum", "bins.csv", "--complex-matrix", "x.npy",
                "--reassign", "--floor-db", -110, "--features", "features.csv",
                "--psd", "psd.csv", "--mel", "mel.csv", "--mel-bands", len(triangles)]
        if band:
            args += ["--min-hz", (first - .25)*hz, "--max-hz", (last + .25)*hz]
        proc = subprocess.run(list(map(str, args)), capture_output=True, cwd=path, timeout=20)
        self.assertEqual(proc.returncode, 0, proc.stderr)

        spectra, features, psd, mel = (table(path / name) for name in
                                       ("bins.csv", "features.csv", "psd.csv", "mel.csv"))
        count = len(starts)
        self.assertEqual(len(spectra), count * len(bins))
        self.assertEqual(len(features), count)
        self.assertEqual(len(mel), count * len(triangles))
        self.assertEqual([int(row["bin"]) for row in psd], list(bins))
        data = (path / "x.npy").read_bytes()
        offset = 10 + struct.unpack_from("<H", data, 8)[0]
        self.assertEqual(ast.literal_eval(data[10:offset].decode("ascii")),
                         dict(descr="<c16", fortran_order=False, shape=(count, len(bins))))
        matrix = [complex(r, i) for r, i in struct.iter_unpack("<dd", data[offset:])]
        self.assertEqual(len(matrix), len(spectra))

        hann = [math.sin(math.pi*j/m)**2 for j in range(m)]
        gain = math.fsum(hann)
        norm = math.fsum(w*w for w in hann)
        derivative = [math.pi/m * math.sin(math.tau*j/m) for j in range(m)]
        moment = [j*w for j, w in enumerate(hann)]
        all_powers = []
        valid = 0
        for t, offset in enumerate(starts):
            signal = x[offset:offset + m]
            center = (start + offset + m/2) / rate
            raw = dft(signal, hann, n)
            times = dft(signal, moment, n)
            slopes = dft(signal, derivative, n)
            powers = {}
            feature = features[t]
            self.assertEqual(int(feature["valid_samples"]), len(signal))
            batch = spectra[t*len(bins):(t+1)*len(bins)]
            bands = mel[t*len(triangles):(t+1)*len(triangles)]
            for row in batch + bands + [feature]:
                self.assertEqual((int(row["frame"]), int(row["start_sample"])), (t, start + offset))
                self.close(row["time_s"], center)
            for i, (k, row) in enumerate(zip(bins, batch)):
                self.assertEqual(int(row["bin"]), k)
                self.close(row["frequency_hz"], k*hz)
                factor = 1 if k in (0, n//2) else 2
                expected = factor * raw[k] / gain
                self.assertLess(abs(matrix[t*len(bins) + i] - expected), 1e-12)
                self.close(row["amplitude"], abs(expected))
                powers[k] = factor * abs(raw[k])**2 / (n * norm)
                self.close(float(row["amplitude"])**2 * (2/factor)*m/(3*n), powers[k])

                # Uncentered sample moment gives the local offset directly.
                fields = [row[key] for key in POSITION]
                if abs(expected) >= 10**(-110/20):
                    u = (times[k] / raw[k]).real
                    f = k/n - (slopes[k] / raw[k]).imag/math.tau
                    if 0 <= u < len(signal) and -1e-10 <= f <= .5 + 1e-10:
                        self.close(fields[0], u, 1e-7)
                        self.close(fields[1], (start + offset + u)/rate, 1e-10)
                        self.close(fields[2], rate * min(.5, max(0., f)), 1e-6)
                        valid += 1
                        continue
                self.assertEqual(fields, [""]*3)

            total = math.fsum(powers.values())
            self.close(feature["band_power"], total)
            if band is None:
                time_energy = math.fsum((s*w)**2 for s, w in zip(signal, hann)) / norm
                self.close(feature["band_power"], time_energy)
            for j, (row, (_, _, _, weights)) in enumerate(zip(bands, triangles)):
                self.assertEqual((int(row["band"]), int(row["bins"])), (j, len(weights)))
                self.close(row["power"], math.fsum(powers[k]*w for k, w in weights))
            all_powers.append(powers)
        self.assertGreater(valid, 0)
        for row, k in zip(psd, bins):
            self.assertEqual(int(row["frames"]), count)
            mean = math.fsum(p[k] for p in all_powers) / count
            self.close(row["mean_power"], mean)
            self.close(row["psd_per_hz"], mean / hz, 1e-16)

    def test_small_even_lengths_and_odd_hops(self):
        self.check(signal_data(41), 18, 32, 7)
        self.check(signal_data(77), 30, 64, 11, band=(2, 26))

    def test_almost_unpadded_constant_then_silence(self):
        self.check([.375]*30 + [0.]*30, 30, 32, 30)

    def test_short_crop_impulse_on_last_real_sample(self):
        self.check([0.]*12 + [.625], 50, 128, 17)

    def test_25_ms_at_16_khz(self):
        self.check(signal_data(623), 400, 512, 160, rate=16000)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
