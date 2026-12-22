"""Check little-endian NPY payloads by direct quadrature, CSV and inversion."""

import ast
import cmath
import csv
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
RATE = 11003


def ieee(path, values, bits):
    code = {32: "f", 64: "d"}[bits]
    payload = struct.pack(f"<{len(values)}{code}", *values)
    width = bits // 8
    fmt = struct.pack("<HHIIHHH", 3, 1, RATE, RATE * width, width, bits, 0)
    head = b"WAVEfmt " + struct.pack("<I", len(fmt)) + fmt
    head += struct.pack("<4sII4sI", b"fact", 4, len(values), b"data", len(payload))
    path.write_bytes(b"RIFF" + struct.pack("<I", len(head) + len(payload)) + head + payload)
    return struct.unpack(f"<{len(values)}{code}", payload)


class MatrixTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="sweepglass matrices ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / "source.wav"

    def read_array(self, data, shape, dtype):
        """Read exactly one NPY 1.0 array with a fixed 128-byte header."""
        self.assertEqual(data[:8], b"\x93NUMPY\x01\x00")
        length, = struct.unpack_from("<H", data, 8)
        self.assertEqual(length, 118)
        text = data[10:10 + length].decode("ascii")
        self.assertTrue(text.endswith("\n"))
        header = ast.literal_eval(text)
        self.assertEqual(header, {"descr": dtype, "fortran_order": False, "shape": shape})
        self.assertIs(header["fortran_order"], False)
        self.assertTrue(all(type(d) is int for d in header["shape"]))
        payload = data[128:]
        self.assertEqual(len(payload), math.prod(shape) * int(dtype[2:]))
        if dtype == "<f8":
            return [v for v, in struct.iter_unpack("<d", payload)]
        return [complex(a, b) for a, b in struct.iter_unpack("<dd", payload)]

    def check(self, left, *, right=None, channel="mix", floating=None, start=0, end=None,
              m=32, n=32, hop=11, band=None):
        if floating:
            samples = ieee(self.source, left, floating)
        else:
            raw = left if right is None else [v for pair in zip(left, right) for v in pair]
            with wave.open(str(self.source), "wb") as file:
                file.setparams((1 if right is None else 2, 2, RATE, len(left), "NONE", "PCM"))
                file.writeframes(struct.pack(f"<{len(raw)}h", *raw))
            if right is None or channel == 2:
                samples = [v / 32768 for v in (left if right is None else right)]
            else:
                sign = -1 if channel == "side" else 1
                samples = [(l + sign * r) / 65536 for l, r in zip(left, right)]
        end = len(samples) if end is None else end
        x = samples[start:end]
        first, last = band or (0, n // 2)
        bins = range(first, last + 1)
        offsets = range(0, max(1, len(x) - m + 1), hop)
        shape = (len(offsets), len(bins))
        args = [BINARY, self.source, "--force", "--quiet", "--window", m, "--fft", n,
                "--hop", hop, "--start-sample", start, "--end-sample", end,
                "--channel", channel, "--floor-db", -19]
        if floating:
            args.append("--allow-float")
        if band:
            args += ["--min-hz", first * RATE / n, "--max-hz", last * RATE / n]

        def run(*opts):
            result = subprocess.run(list(map(str, [*args, *opts])), cwd=self.root,
                                    capture_output=True, timeout=20)
            self.assertEqual(result.returncode, 0, f"{result.args!r}\n{result.stderr!r}")

        mag, complex_file, table = [self.root / name for name in ("mag.npy", "phasors.npy", "bins.csv")]
        run("--matrix", mag)
        magnitude_bytes = mag.read_bytes()
        run("--complex-matrix", complex_file)
        phasor_bytes = complex_file.read_bytes()
        csv_opts = ("--spectrum", table, "--phase", "--reassign")
        run(*csv_opts)
        old = table.read_bytes()
        run(*csv_opts, "--matrix", mag, "--complex-matrix", complex_file,
            "--png", "tiny.png", "--max-width", 2, "--max-height", 2)
        self.assertEqual(mag.read_bytes(), magnitude_bytes)
        self.assertEqual(complex_file.read_bytes(), phasor_bytes)
        self.assertEqual(table.read_bytes(), old)
        with table.open(newline="", encoding="ascii") as file:
            rows = list(csv.DictReader(file))
        a = self.read_array(magnitude_bytes, shape, "<f8")
        z = self.read_array(phasor_bytes, shape, "<c16")
        self.assertEqual(len(rows), len(z))
        self.assertEqual(magnitude_bytes[128:],
                         b"".join(struct.pack("<d", float(r["amplitude"])) for r in rows))

        roots = [cmath.exp(-1j * math.tau * j / n) for j in range(n)]
        roots[::n // 4] = [1, -1j, -1, 1j]
        for frame, offset in enumerate(offsets):
            values = x[offset:offset + m]
            weighted = [v * math.sin(math.pi * j / m)**2 for j, v in enumerate(values)]
            weighted += [0.] * (n - len(weighted))
            tol = max(map(abs, values)) * 3e-13
            for j, k in enumerate(bins):
                i = frame * shape[1] + j
                row = rows[i]
                self.assertEqual((int(row["frame"]), int(row["start_sample"]), int(row["bin"])),
                                 (frame, start + offset, k))
                terms = [v * roots[(k * t) % n] for t, v in enumerate(weighted[:m])]
                dft = complex(math.fsum(t.real for t in terms), math.fsum(t.imag for t in terms))
                expected = dft * ((2 if k in (0, n // 2) else 4) / m)
                self.assertLessEqual(abs(z[i] - expected), tol, (frame, k, z[i], expected))
                self.assertAlmostEqual(a[i], abs(expected), delta=tol)
                self.assertTrue(math.isclose(a[i], abs(z[i]), rel_tol=1e-14))
                if row["phase_rad"]:
                    unit = cmath.exp(1j * float(row["phase_rad"]))
                    self.assertLessEqual(abs(unit - z[i] / abs(z[i])), 1e-12)
            if band is None:
                # The stored phasors already fold in the negative-frequency terms.
                values = z[frame * len(bins):(frame + 1) * len(bins)]
                for t, expected in enumerate(weighted):
                    total = math.fsum((c * roots[-t * k % n]).real for k, c in enumerate(values))
                    self.assertAlmostEqual(total * m / (2 * n), expected, delta=tol)
        return a, z

    def test_signed_tones_endpoints_and_silence(self):
        dc = [8192] * 32
        nyquist = [8192, -8192] * 16
        sine = [0, 16384, 0, -16384] * 8
        a, z = self.check(dc + nyquist + sine + [-v for v in sine] + [0] * 32, hop=32)
        self.assertEqual(z[0], .25 + 0j)
        self.assertAlmostEqual(z[17 + 16], .25 + 0j, delta=1e-14)
        self.assertAlmostEqual(z[34 + 8], -.5j, delta=1e-14)
        self.assertAlmostEqual(z[51 + 8], .5j, delta=1e-14)
        self.assertEqual(a[-17:], [0.] * 17)
        self.assertEqual(z[-17:], [0j] * 17)

    def test_short_impulse_and_single_cell_crop(self):
        x = [32767] * 9 + [0] * 7 + [16384] + [0] * 3 + [-32768] * 4
        _, all_bins = self.check(x, start=9, end=20, n=128)
        _, one = self.check(x, start=9, end=20, n=128, band=(13, 13))
        self.assertEqual(one, [all_bins[13]])
        self.assertAlmostEqual(cmath.phase(one[0]), math.tau * (1 - 7 * 13 / 128), delta=1e-12)
        self.check([26872], n=128)

    def test_irregular_hops_stereo_mix_and_absolute_bin_crop(self):
        rng = random.Random(513214)
        left, right = [[rng.randrange(-28000, 28000) for _ in range(153)] for _ in range(2)]
        for channel in ("mix", "side", 2):
            with self.subTest(channel=channel):
                self.check(left, right=right, channel=channel, start=13, end=139,
                           m=16, n=64, hop=5, band=(3, 23))

    def test_chirp_in_both_float_formats(self):
        chirp = [.13 + .72 * math.sin(.17 + math.tau * (561.7 * t + 27000 * t * t))
                 for t in (i / RATE for i in range(257))]
        for bits in (32, 64):
            with self.subTest(bits=bits):
                self.check(chirp, floating=bits, m=64, n=128, hop=17, start=11, end=245)

    def test_below_display_floor_and_pcm_resolution(self):
        level = 2**-90
        a, z = self.check([0., level, 0., -level] * 19, floating=64, n=64)
        self.assertAlmostEqual(a[16], level, delta=level * 1e-13)
        self.assertAlmostEqual(z[16], -level * 1j, delta=level * 1e-13)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
