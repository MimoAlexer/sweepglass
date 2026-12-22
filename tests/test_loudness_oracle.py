"""Direct-form K weighting, tenth-second histories and two-stage gating."""

from array import array
import csv
import io
import json
import math
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
FIELDS = ["tick", "end_sample_exclusive", "end_s", "momentary_lufs", "short_term_lufs"]
# Fixed De Man coefficients per rate, ordered b0, b1, b2, a1, a2 with a0=1.
FILTERS = {
    48000: ((1.53512485958697, -2.69169618940638, 1.19839281085285,
             -1.69065929318241, .73248077421585),
            (1., -2., 1., -1.99004745483398, .99007225036621)),
    11025: ((1.3865361929457163, -1.311513919936862, .46380830843465626,
             -.7281015380211461, .2669321194646565),
            (1., -2., 1., -1.9570257313221775, .9574880195018185)),
    11003: ((1.3861826474478653, -1.3082993779533856, .4626695042978325,
             -.7257554912339917, .26630826502630406),
            (1., -2., 1., -1.95694072329054, .9574048421716174)),
}


def filter_samples(samples, coefficients):
    b0, b1, b2, a1, a2 = coefficients
    x1 = x2 = y1 = y2 = 0.
    for x in samples:
        y = b0*x + b1*x1 + b2*x2 - a1*y1 - a2*y2
        yield y
        x1, x2, y1, y2 = x, x1, y, y1


def level(power):
    return -.691 + 10 * math.log10(power) if power else -math.inf


def displayed(power):
    value = level(power)
    return value if value >= -240 else None


def expected(signal, rate, first):
    shelf, highpass = FILTERS[rate]
    weighted = filter_samples(filter_samples(signal, shelf), highpass)
    energy = [x * x for x in weighted]
    edges = [(rate * t + 9) // 10 for t in range(len(signal) * 10 // rate + 1)]

    def powers(width):
        # Direct sums weight all real samples equally, including at rates
        # whose adjacent tenths differ by a sample.
        return [math.fsum(energy[i:j]) / (j - i) for i, j in zip(edges, edges[width:])]

    m, s = powers(4), powers(30)
    history = []
    for t, stop in enumerate(edges[1:], 1):
        history.append([t, first + stop, (first + stop) / rate,
                        displayed(m[t-4]) if t >= 4 else None,
                        displayed(s[t-30]) if t >= 30 else None])
    absolute = [p for p in m if level(p) >= -70]
    relative = effective = integrated = None
    kept = []
    if absolute:
        relative = level(math.fsum(absolute) / len(absolute)) - 10
        effective = max(-70., relative)
        kept = [p for p in absolute if level(p) >= effective]
        integrated = level(math.fsum(kept) / len(kept))
    stats = dict(sample_rate_hz=rate, start_sample=first, end_sample_exclusive=first + len(signal),
                 samples=len(signal), history_rows=len(history),
                 unused_tail_samples=len(signal) - edges[-1], momentary_blocks=len(m),
                 short_term_blocks=len(s), absolute_gate_lufs=-70., absolute_blocks=len(absolute),
                 relative_gate_lufs=relative, effective_gate_lufs=effective,
                 integrated_blocks=len(kept), integrated_lufs=integrated,
                 max_momentary_lufs=displayed(max(m, default=0.)),
                 max_short_term_lufs=displayed(max(s, default=0.)))
    return stats, history


def wav(channels, rate, floating):
    count = len(channels)
    size = len(channels[0])
    values = (v for frame in zip(*channels) for v in frame)
    pcm = array("d", values) if floating else array("h", (round(v * 32768) for v in values))
    if sys.byteorder != "little":
        pcm.byteswap()
    stride = count * pcm.itemsize
    fmt = struct.pack("<HHIIHH", 3 if floating else 1, count, rate, rate * stride,
                      stride, 8 * pcm.itemsize)
    if floating:
        fmt += b"\0\0"
    head = b"WAVEfmt " + struct.pack("<I", len(fmt)) + fmt
    if floating:
        head += struct.pack("<4sII", b"fact", 4, size)
    body = head + struct.pack("<4sI", b"data", stride * size) + pcm.tobytes()
    return b"RIFF" + struct.pack("<I", len(body)) + body


def khz(tenths):
    return [round(code * math.sin(math.tau * i / 48)) / 32768
            for code in tenths for i in range(4800)]


class LoudnessOracleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.version = subprocess.check_output([BINARY, "--version"], text=True, timeout=10).split()[-1]

    def check(self, x, rate, channel="mix", *, floating=False, cancel=False, first=413):
        temp = tempfile.TemporaryDirectory(prefix="sweepglass loudness ")
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        if not floating:
            x = [round(v * 32768) / 32768 for v in x]
        primary = [.875] * first + x + [-.875] * 200
        channels = [primary]
        if channel == "2":
            channels.insert(0, [.625] * len(primary))
        elif channel == "side" or cancel:
            channels.append([-v for v in primary])
        source = root / "levels.wav"
        source.write_bytes(wav(channels, rate, floating))
        stats, history = expected([0.] * len(x) if cancel else x, rate, first)
        stats.update(channel=channel, version=self.version)

        def run(*options):
            args = [BINARY, source, "--quiet", "--start-sample", first,
                    "--end-sample", first + len(x), "--channel", channel, *options]
            if floating:
                args.append("--allow-float")
            proc = subprocess.run(list(map(str, args)), cwd=root, capture_output=True, timeout=20)
            self.assertEqual(proc.returncode, 0, f"{proc.args!r}\n{proc.stderr!r}")

        run("--loudness", "meter.json")
        run("--loudness-history", "ticks.csv")
        run("--loudness", "both.json", "--loudness-history", "both.csv",
            "--fft", 512, "--window", 256, "--hop", 117, "--features", "features.csv",
            "--min-hz", 2000, "--max-hz", 3500)
        report = (root / "meter.json").read_bytes()
        lines = (root / "ticks.csv").read_bytes()
        self.assertEqual(report, (root / "both.json").read_bytes())
        self.assertEqual(lines, (root / "both.csv").read_bytes())
        doc = json.loads(report)
        self.assertEqual(set(doc), set(stats))
        for k, desired in stats.items():
            if isinstance(desired, float):
                self.assertAlmostEqual(doc[k], desired, delta=2e-7, msg=k)
            else:
                self.assertEqual(doc[k], desired, k)
        rows = list(csv.reader(io.StringIO(lines.decode("ascii"))))
        self.assertEqual(rows[0], FIELDS)
        self.assertEqual(len(rows), 1 + len(history))
        for row, desired in zip(rows[1:], history):
            self.assertEqual(len(row), len(FIELDS))
            self.assertEqual(row[:2], list(map(str, desired[:2])))
            self.assertAlmostEqual(float(row[2]), desired[2], delta=1e-11)
            for field, val, goal in zip(FIELDS[3:], row[3:], desired[3:]):
                if goal is None:
                    self.assertEqual(val, "", (row[0], field))
                else:
                    self.assertAlmostEqual(float(val), goal, delta=2e-7, msg=(row[0], field))
        return doc, rows[1:]

    def test_stepped_program_uses_both_gates_and_ignores_loud_tail(self):
        signal = khz([4] * 7 + [160] * 7 + [16384] * 11 + [0] * 9 + [740] * 8)
        doc, _ = self.check(signal + [.875] * 4799, 48000, "2")
        self.assertEqual(doc["unused_tail_samples"], 4799)
        self.assertLess(0, doc["integrated_blocks"])
        self.assertLess(doc["integrated_blocks"], doc["absolute_blocks"])
        self.assertLess(doc["absolute_blocks"], doc["momentary_blocks"])
        self.assertGreater(doc["effective_gate_lufs"], -70)
        self.assertAlmostEqual(doc["max_momentary_lufs"], -9.025, delta=.03)

    def test_low_tones_below_and_just_above_absolute_gate(self):
        low, _ = self.check(khz([5] * 7), 48000)
        self.assertLess(low["max_momentary_lufs"], -70)
        self.assertIsNone(low["integrated_lufs"])
        soft, _ = self.check(khz([20] * 7), 48000)
        self.assertLess(soft["relative_gate_lufs"], -70)
        self.assertEqual(soft["effective_gate_lufs"], -70)
        self.assertEqual(soft["integrated_blocks"], 4)

    def test_side_channel_fractional_tenths_and_complete_short_term(self):
        rate = 11025
        samples = [.23 * math.cos(math.tau * i / 70) + ((i * 37) % 113 - 56) / 1024
                   for i in range(rate * 3 + 4567)]
        doc, rows = self.check(samples, rate, "side", first=73)
        self.assertEqual([int(r[1]) - 73 for r in rows[:4]], [1103, 2205, 3308, 4410])
        self.assertNotEqual(rows[29][4], "")
        self.assertEqual(doc["short_term_blocks"], 5)

    def test_short_selections_and_silent_mix(self):
        for n in (1, 1102, 4409, 4410):
            with self.subTest(n=n):
                doc, _ = self.check([.375] * n, 11025)
                self.assertEqual(doc["momentary_blocks"], int(n == 4410))
        doc, rows = self.check(khz([12000] * 31), 48000, cancel=True)
        self.assertTrue(all(r[3:] == ["", ""] for r in rows))
        self.assertIsNone(doc["max_short_term_lufs"])

    def test_tiny_binary64_values_and_display_floor(self):
        rate = 11003
        x = [math.sin(math.tau * 873 * i / rate) * (2e-13 if i < rate // 2 else 3e-12)
             for i in range(rate + 797)]
        doc, rows = self.check(x, rate, floating=True)
        self.assertEqual(rows[3][3], "")
        self.assertGreater(float(rows[-1][3]), -240)
        self.assertIsNone(doc["integrated_lufs"])


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
