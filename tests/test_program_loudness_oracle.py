"""Independent per-channel K filtering and weighted loudness block tests."""

import csv
import io
from itertools import islice
import json
import math
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest

if __package__:
    from .test_float_oracle import RATE, ieee
    from .test_loudness_oracle import FIELDS, FILTERS, displayed, filter_samples, khz, level, wav
else:
    from test_float_oracle import RATE, ieee
    from test_loudness_oracle import FIELDS, FILTERS, displayed, filter_samples, khz, level, wav


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
START = 137


def weighted_reference(channels, gains, rate):
    """Accumulate independent tenths of energy before either loudness gate."""
    n = len(channels[0])
    edges = [(rate * t + 9) // 10 for t in range(n * 10 // rate + 1)]
    energy = [0.] * (len(edges) - 1)
    shelf, highpass = FILTERS[rate]
    for channel, weight in zip(channels, gains):
        y = filter_samples(filter_samples(channel, shelf), highpass)
        for i, (a, b) in enumerate(zip(edges, edges[1:])):
            energy[i] += weight * math.fsum(v * v for v in islice(y, b - a))

    def blocks(size):
        return [math.fsum(energy[i-size:i]) / (edges[i] - edges[i-size])
                for i in range(size, len(edges))]

    m, s = blocks(4), blocks(30)
    history = [(tick, START + edge, (START + edge) / rate,
                displayed(m[tick-4]) if tick >= 4 else None,
                displayed(s[tick-30]) if tick >= 30 else None)
               for tick, edge in enumerate(edges[1:], 1)]
    absolute = [p for p in m if level(p) >= -70]
    relative = gate = integrated = None
    keep = []
    if absolute:
        relative = level(math.fsum(absolute) / len(absolute)) - 10
        gate = max(relative, -70.)
        keep = [p for p in absolute if level(p) >= gate]
        integrated = level(math.fsum(keep) / len(keep))
    return dict(start_sample=START, end_sample_exclusive=START + n, samples=n,
                sample_rate_hz=rate, history_rows=len(history), unused_tail_samples=n-edges[-1],
                momentary_blocks=len(m), short_term_blocks=len(s),
                absolute_gate_lufs=-70., absolute_blocks=len(absolute),
                relative_gate_lufs=relative, effective_gate_lufs=gate,
                integrated_blocks=len(keep), integrated_lufs=integrated,
                max_momentary_lufs=displayed(max(m, default=0.)),
                max_short_term_lufs=displayed(max(s, default=0.))), history


class ProgramTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="sweepglass program ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.version = subprocess.check_output([BINARY, "--version"], text=True).split()[-1]

    def source(self, channels, mask=None):
        self.rate = 48000 if mask is None else RATE
        self.channels = channels
        self.n = len(channels[0])
        full = [[.75] * START + x + [-.5] * 313 for x in channels]
        data = wav(full, self.rate, False) if mask is None else ieee(full, 64, mask)[0]
        self.path = self.root / "source.wav"
        self.path.write_bytes(data)

    def run_cli(self, mode, *options):
        args = [BINARY, self.path, "--quiet", "--start-sample", START,
                "--end-sample", START + self.n, "--allow-float"]
        if mode:
            args += ["--loudness-mode", mode]
        with tempfile.TemporaryDirectory(dir=self.root) as work:
            cmd = list(map(str, [*args, *options]))
            proc = subprocess.run(cmd, cwd=work, capture_output=True, timeout=20)
            self.assertEqual(proc.returncode, 0, f"{cmd!r}\n{proc.stderr!r}")
            return {p.name: p.read_bytes() for p in Path(work).iterdir()}

    def check(self, mode, weights, *, channel="mix", pair=None, selected=None):
        options = ["--channel", channel]
        if pair:
            options += ["--pair", pair]
        report = ["--loudness", "report.json"]
        history = ["--loudness-history", "ticks.csv"]
        results = self.run_cli(mode, *options, *report, *history,
                               "--float-audio", "selected.wav")
        if selected is not None:
            self.assertEqual(results["selected.wav"][58:], struct.pack(f"<{self.n}d", *selected))
        if mode == "signal":
            raw = self.run_cli(None, *options, *report, *history)
            self.assertEqual(raw["report.json"], results["report.json"])
            self.assertEqual(raw["ticks.csv"], results["ticks.csv"])
            expected, rows = weighted_reference([selected], [1.], self.rate)
            expected["channel"] = channel
        else:
            expected, rows = weighted_reference(self.channels, weights, self.rate)
            expected.update(channel=mode, channel_weights=weights)
        expected["version"] = self.version
        doc = json.loads(results["report.json"])
        self.assertEqual(set(doc), set(expected))
        for k, v in expected.items():
            if isinstance(v, float):
                self.assertAlmostEqual(doc[k], v, delta=2e-7, msg=k)
            else:
                self.assertEqual(doc[k], v, k)
        table = list(csv.reader(io.StringIO(results["ticks.csv"].decode("ascii"))))
        self.assertEqual(table[0], FIELDS)
        self.assertEqual(len(table), len(rows) + 1)
        for row, values in zip(table[1:], rows):
            self.assertEqual(len(row), 5)
            self.assertEqual(row[:2], list(map(str, values[:2])))
            self.assertAlmostEqual(float(row[2]), values[2], delta=1e-11)
            for cell, desired in zip(row[3:], values[3:]):
                if desired is None:
                    self.assertEqual(cell, "")
                else:
                    self.assertAlmostEqual(float(cell), desired, delta=2e-7)
        return doc, results["ticks.csv"]

    def test_signal_cancellation_and_stereo_energy(self):
        a = khz([8192] * 8)
        self.source([a, [-v for v in a]])
        mixed, _ = self.check("signal", None, selected=[0.] * len(a))
        self.assertIsNone(mixed["integrated_lufs"])
        left, _ = self.check("signal", None, channel="1", selected=a)
        pair, ticks = self.check("pair", [1, 1])
        program, other = self.check("program", [1, 1])
        self.assertEqual(ticks, other)
        self.assertEqual(program["integrated_lufs"], pair["integrated_lufs"])
        self.assertAlmostEqual(pair["integrated_lufs"] - left["integrated_lufs"],
                               10 * math.log10(2.), delta=1e-9)
        self.assertEqual(self.run_cli("pair", "--loudness-history", "h")["h"], ticks)

    def test_full_surround_routing_fractional_clock_and_joint_gates(self):
        # FL, FR, FC, LFE, BL, BR, SL, SR. The loud LFE signal is excluded
        # from the program, yet contributes at unit weight to its chosen pair.
        n = RATE * 34 // 10 + 179

        def sample(j, i):
            t = i * 10 // RATE
            gain = (.00004 if t < 6 else .002 if t < 12 else .35 if t < 23 else .008)
            amp = .7 if j == 3 else gain * (j+1) / 8
            return amp * math.sin(math.tau * (151 + 77*j) * i / RATE + j * .37)

        data = [[sample(j, i) for i in range(n)] for j in range(8)]
        self.source(data, 0x63f)
        weights = [1, 1, 1, 0, 1.41, 1.41, 1.41, 1.41]
        report, ticks = self.check("program", weights, channel="LFE", selected=data[3])
        side = [(r - l) / 2 for r, l in zip(data[7], data[0])]
        rerouted = self.check("program", weights, channel="side", pair="SR,FL", selected=side)
        self.assertEqual((report, ticks), rerouted)
        self.assertLess(report["integrated_blocks"], report["absolute_blocks"])
        self.assertLess(report["absolute_blocks"], report["momentary_blocks"])
        self.assertEqual(report["short_term_blocks"], 5)
        self.assertEqual(json.loads(self.run_cli("program", "--loudness", "j")["j"]), report)
        self.assertEqual(self.run_cli("program", "--loudness-history", "h")["h"], ticks)

        gains = [0, 0, 0, 1, 0, 0, 1, 0]
        pair = self.check("pair", gains, channel="2", pair="lfe,SL", selected=data[1])
        self.assertEqual(self.check("pair", gains, pair="7,4"), pair)
        self.assertGreater(pair[0]["integrated_lufs"], report["integrated_lufs"])

    def test_sparse_mask_lfe_silence_and_surround_power_factor(self):
        # FC, LFE, BL are the first, second and third stored channels.
        tone = [.375 * math.sin(math.tau * 503 * i / RATE) for i in range(RATE)]
        zero = [0.] * len(tone)
        levels = []
        for index in range(3):
            data = [zero] * 3
            data[index] = tone
            self.source(data, 0x1c)
            doc, _ = self.check("program", [1, 0, 1.41])
            levels.append(doc["integrated_lufs"])
        self.assertIsNone(levels[1])
        self.assertAlmostEqual(levels[2] - levels[0], 10 * math.log10(1.41), delta=1e-9)

    def test_unmasked_mono_and_indexed_pair(self):
        a = khz([5000] * 5)
        self.source([a])
        self.assertEqual(self.check("signal", None, selected=a)[1],
                         self.check("program", [1])[1])
        self.source([[.25] * len(a), a, [-.125] * len(a), [-v for v in a]])
        _, history = self.check("pair", [0, 1, 0, 1], pair="4,2", channel="1",
                                selected=[.25] * len(a))
        self.assertEqual(self.run_cli("pair", "--pair", "2,4",
                                     "--loudness-history", "h")["h"], history)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
