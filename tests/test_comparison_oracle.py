"""Direct Welch, difference-signal and cross-spectrum checks for --compare."""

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

if __package__:
    from .test_float_oracle import RATE, chunk, ieee
else:
    from test_float_oracle import RATE, chunk, ieee


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
EPS = 256 * sys.float_info.epsilon
HEADER = ("bin,frequency_hz,frames,reference_psd_per_hz,input_psd_per_hz,"
          "difference_psd_per_hz,change_db,coherence,phase_deg").split(",")


def pcm(channels):
    stride = 2 * len(channels)
    fmt = struct.pack("<HHIIHH", 1, len(channels), RATE, RATE * stride, stride, 16)
    raw = b"".join(struct.pack("<h", round(v * 32768)) for row in zip(*channels) for v in row)
    return chunk(b"RIFF", b"WAVE" + chunk(b"fmt ", fmt) + chunk(b"data", raw))


def direct(reference, signal, m, n, hop):
    """Use separate time-domain subtraction to retain arbitrarily small differences."""
    delta = [x - y for x, y in zip(signal, reference)]
    window = [math.sin(math.pi * j / m)**2 for j in range(m)]
    energy = math.fsum(w * w for w in window)
    roots = [cmath.exp(-1j * math.tau * k / n) for k in range(n)]
    roots[::n // 4] = [1, -1j, -1, 1j]
    copies = [1] + [2] * (n // 2 - 1) + [1]
    offsets = range(0, max(1, len(signal) - m + 1), hop)

    def dft(x, start):
        weighted = [s * v for s, v in zip(x[start:start + m], window)]
        result = []
        for k in range(n // 2 + 1):
            z = [v * roots[j * k % n] for j, v in enumerate(weighted)]
            result.append(complex(math.fsum(c.real for c in z), math.fsum(c.imag for c in z)))
        return result

    def analyze(x):
        frames = [dft(x, offset) for offset in offsets]
        floor = EPS**2 * math.fsum(max((c * abs(z))**2 for c, z in zip(copies, frame))
                                  for frame in frames)
        columns = list(zip(*frames))
        power = [math.fsum(abs(v)**2 for v in column) for column in columns]
        return columns, power, [c * c * p > floor for c, p in zip(copies, power)]

    ref, a, ref_ok = analyze(reference)
    inp, b, inp_ok = analyze(signal)
    _, d, _ = analyze(delta)
    result = []
    for k, c in enumerate(copies):
        scale = c / (len(offsets) * RATE * energy)
        change = coherence = phase = None
        if ref_ok[k] and inp_ok[k]:
            products = [u.conjugate() * v for u, v in zip(ref[k], inp[k])]
            cross = complex(math.fsum(z.real for z in products), math.fsum(z.imag for z in products))
            geometric = math.sqrt(a[k]) * math.sqrt(b[k])
            if len(offsets) >= 2:
                coherence = (abs(cross) / geometric)**2
            if abs(cross) > EPS * geometric:
                phase = math.degrees(cmath.phase(cross))
            if phase is not None or coherence is not None:
                change = 10 * math.log10(b[k] / a[k])
        result.append((a[k] * scale, b[k] * scale, d[k] * scale, change, coherence, phase))
    return len(offsets), result


def table(path):
    with path.open(encoding="ascii", newline="") as file:
        reader = csv.DictReader(file)
        return reader.fieldnames, list(reader)


class ComparisonTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="sweepglass compare ")
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def invoke(self, source, *args):
        cmd = [BINARY, source, "--quiet", "--force", *args]
        result = subprocess.run(list(map(str, cmd)), cwd=self.root, capture_output=True, timeout=20)
        self.assertEqual(result.returncode, 0, f"{result.args!r}\n{result.stderr!r}")

    def check(self, reference, signal, *, m=32, n=32, hop=11, start=13, ref_start=None,
              band=None, data=None, reference_data=None, extra=()):
        self.assertEqual(len(signal), len(reference))
        ref_offset = start if ref_start is None else ref_start
        source, other = self.root / "input.wav", self.root / "reference.wav"
        source.write_bytes(data or pcm([[.5] * start + signal + [-.5] * 19]))
        other.write_bytes(reference_data or pcm([[-.75] * ref_offset + reference + [.75] * 7]))
        settings = ["--window", m, "--fft", n, "--hop", hop]
        first, last = band or (0, n // 2)
        if band:
            settings += ["--min-hz", first * RATE / n, "--max-hz", last * RATE / n]
        target = self.root / "comparison.csv"
        full = [*settings, "--start-sample", start, "--end-sample", start + len(signal),
                "--reference", other, "--compare", target, *extra]
        if ref_start is not None:
            full += ["--reference-start", ref_start]
        self.invoke(source, *full)
        initial = target.read_bytes()
        self.invoke(source, *full, "--psd", "primary.csv", "--features", "features.csv")
        self.assertEqual(initial, target.read_bytes())
        header, rows = table(target)
        self.assertEqual(header, HEADER)
        self.assertEqual([int(row["bin"]) for row in rows], list(range(first, last + 1)))
        pair = self.root / "cropped stereo.wav"
        pair.write_bytes(ieee([reference, signal], 64)[0])
        self.invoke(pair, *settings, "--allow-float", "--coherence", "pair.csv")
        _, control = table(self.root / "pair.csv")
        _, primary = table(self.root / "primary.csv")
        self.assertEqual(len(control), len(rows))
        self.assertEqual(len(primary), len(rows))

        count, expected = direct(reference, signal, m, n, hop)
        # A separate tolerance for the difference prevents large input powers
        # from hiding cancellation errors in a very small residual.
        tolerances = [max(r[i] for r in expected) * 1e-24 for i in range(3)]
        for row, stereo, main in zip(rows, control, primary):
            k = int(row["bin"])
            self.assertEqual(int(row["frames"]), count)
            self.assertEqual(float(row["frequency_hz"]), k * RATE / n)
            self.assertTrue(math.isclose(float(row["input_psd_per_hz"]), float(main["psd_per_hz"]),
                                         rel_tol=2e-13))
            for field in ("coherence", "phase_deg"):
                self.assertEqual(row[field], stereo[field])
            for i, (field, value) in enumerate(zip(HEADER[3:], expected[k])):
                observed = row[field]
                if value is None:
                    self.assertEqual(observed, "", (k, field))
                elif field == "phase_deg":
                    self.assertAlmostEqual(math.remainder(float(observed) - value, 360),
                                           0, delta=1e-7, msg=(k, field))
                else:
                    tol = tolerances[i] if i < 3 else 2e-9
                    self.assertTrue(math.isclose(float(observed), value, rel_tol=2e-9, abs_tol=tol),
                                    (k, field, observed, value))
        return rows

    def test_known_gain_delay_and_default_absolute_start(self):
        r = [.5, 0, -.5, 0] * 24
        x = [0, .25, 0, -.25] * 24
        rows = self.check(r, x, hop=32)
        self.assertAlmostEqual(float(rows[8]["change_db"]), 20 * math.log10(.5))
        self.assertAlmostEqual(float(rows[8]["phase_deg"]), -90)
        self.assertAlmostEqual(float(rows[8]["coherence"]), 1)
        self.assertEqual(rows[0]["change_db"], "")

    def test_identical_and_polarity_inverted(self):
        rng = random.Random(7001)
        r = [rng.randrange(-31000, 31000) / 32768 for _ in range(153)]
        for sign in (1, -1):
            with self.subTest(sign=sign):
                rows = self.check(r, [sign * v for v in r], n=64, hop=13, ref_start=0)
                for row in rows:
                    self.assertAlmostEqual(float(row["coherence"]), 1)
                    self.assertEqual(float(row["phase_deg"]), 0 if sign == 1 else 180)
                    self.assertEqual(float(row["change_db"]), 0)
                    power = float(row["difference_psd_per_hz"])
                    self.assertTrue(math.isclose(power, (1 - sign)**2 * float(row["reference_psd_per_hz"]),
                                                 rel_tol=2e-13))

    def test_cancellation_silence_and_single_padded_frame(self):
        rng = random.Random(9403)
        v = [rng.randrange(-27000, 27000) / 32768 for _ in range(32)]
        cancelled = self.check(v + v, v + [-s for s in v], hop=32, ref_start=53)
        for row in cancelled:
            self.assertEqual(float(row["coherence"]), 0)
            self.assertEqual(float(row["change_db"]), 0)
            self.assertEqual(row["phase_deg"], "")
        self.check([0.] * 64, v + v)
        self.check(v + v, [0.] * 64)
        self.check([0.] * 19, [0.] * 19)
        short = self.check(v[:9], v[3:12], n=128, band=(4, 37), ref_start=2)
        self.assertTrue(all(not r["coherence"] and r["phase_deg"] and r["change_db"]
                            for r in short))

    def test_independent_reference_channel_and_nonzero_offset(self):
        rng = random.Random(44403)
        a, b, c, d = [[rng.randrange(-23000, 23000) / 32768 for _ in range(187)] for _ in range(4)]
        source = pcm([a, b])
        other = ieee([c, d], 32, mask=3, rf64=True)[0]
        selected = [(b[i] - a[i]) / 2 for i in range(9, 146)]
        for channel, reference in (
            (None, [(l + r) / 2 for l, r in zip(c, d)]), (1, c), ("fR", d),
            ("mid", [(l + r) / 2 for l, r in zip(c, d)]),
            ("side", [(l - r) / 2 for l, r in zip(c, d)]),
        ):
            with self.subTest(channel=channel):
                flags = ["--channel", "side", "--pair", "2,1", "--allow-float"]
                if channel is not None:
                    flags.extend(["--reference-channel", channel])
                self.check(reference[41:178], selected, start=9, ref_start=41,
                           n=128, m=32, hop=9, band=(3, 44), data=source,
                           reference_data=other, extra=flags)

    def test_tiny_binary64_difference_on_strong_background(self):
        rng = random.Random(881)
        r = [rng.randrange(-30000, 30000) / 32768 for _ in range(128)]
        epsilon = 2**-40
        d = [0., epsilon, 0., -epsilon] * 32
        x = [a + b for a, b in zip(r, d)]
        source = ieee([[.25] * 13 + x], 64)[0]
        other = ieee([r], 64)[0]
        rows = self.check(r, x, hop=32, ref_start=0, data=source, reference_data=other,
                          extra=("--allow-float",))
        peak = float(rows[8]["difference_psd_per_hz"])
        self.assertTrue(math.isclose(peak, epsilon**2 * 32 / (3 * RATE), rel_tol=1e-12))
        total = math.fsum(float(row["difference_psd_per_hz"]) for row in rows) * RATE / 32
        self.assertTrue(math.isclose(total, epsilon**2 / 2, rel_tol=1e-12))


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
