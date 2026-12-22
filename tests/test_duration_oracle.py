"""Cross-check duration controls against exact rational sample counts."""

import csv
from fractions import Fraction
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

if __package__:
    from .test_cli import chunk, fmt, wav
else:
    from test_cli import chunk, fmt, wav


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
START = 23


def samples(milliseconds, rate, quantum):
    """Round a decimal duration to a whole number of quanta, half up."""
    quanta = Fraction(milliseconds) * rate / (1000 * quantum)
    return quantum * int(quanta + Fraction(1, 2))


class DurationTests(unittest.TestCase):
    def source(self, rate, length):
        temp = tempfile.TemporaryDirectory(prefix="sweepglass duration ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        # Unsigned 8-bit mono keeps the byte rate representable even at UINT32_MAX.
        stop = START + length
        raw = bytes((i*i + 37*i + i//7) % 256 for i in range(stop + 19))
        (self.root / "x.wav").write_bytes(wav(fmt(bits=8, rate=rate), chunk(b"data", raw)))
        self.selection = ["--start-sample", START, "--end-sample", stop]

    def call(self, *args, code=0):
        cmd = [BINARY, "x.wav", *self.selection, *args]
        reply = subprocess.run(list(map(str, cmd)), cwd=self.root, capture_output=True, timeout=20)
        self.assertEqual(reply.returncode, code, (cmd, reply.stderr))
        return reply.stdout

    def check(self, rate, window, hop, fft="auto", *, length=173, compare=False):
        self.source(rate, length)
        # Decimal strings specify milliseconds. Integers specify counts.
        m = samples(window, rate, 2) if isinstance(window, str) else window
        n = 1 << (m-1).bit_length() if fft == "auto" else (fft or 2048)
        if m is None:
            m = n
        h = samples(hop, rate, 1) if isinstance(hop, str) else hop
        if h is None:
            h = m//4
        controls = [] if fft is None else ["--fft", fft]
        for name, value in (("--window", window), ("--hop", hop)):
            if value is not None:
                controls.extend([name + ("-ms" if isinstance(value, str) else ""), value])

        grid = json.loads(self.call("--inspect", *controls))["stft"]
        starts = range(START, START + max(1, length - m + 1), h)
        expect = dict(window_samples=m, fft=n, hop=h, frames=len(starts), bins=n//2 + 1,
                      bin_hz=rate/n, hop_s=h/rate, zero_padding_per_frame=n-m,
                      first_center_s=(starts[0] + m//2)/rate,
                      last_center_s=(starts[-1] + m//2)/rate,
                      padded_samples=max(0, m-length), ignored_tail_samples=max(0, length-m) % h)
        self.assertEqual({key: grid[key] for key in expect}, expect)
        if not compare:
            return
        counts = ["--window", m, "--fft", n, "--hop", h]
        self.assertEqual(grid, json.loads(self.call(*counts, "--inspect"))["stft"])
        outputs = ("features", "complex-matrix", "mel")
        for prefix, args in (("duration", controls), ("counts", counts)):
            options = ["--quiet", "--mel-bands", 7]
            for name in outputs:
                options.extend(["--" + name, f"{prefix}.{name}"])
            self.call(*args, *options)
        for name in outputs:
            got = (self.root / f"duration.{name}").read_bytes()
            self.assertTrue(got)
            self.assertEqual(got, (self.root / f"counts.{name}").read_bytes(), name)
        with (self.root / "duration.features").open(encoding="ascii", newline="") as file:
            rows = list(csv.DictReader(file))
        self.assertEqual([int(row["start_sample"]) for row in rows], list(starts))
        self.assertEqual([float(row["time_s"]) for row in rows],
                         [(s + m//2)/rate for s in starts])

    def test_one_nanosecond_across_two_rounding_boundaries(self):
        # At 8 kHz a 33-sample tie also moves the auto FFT from 32 to 64.
        for window, hop in (("4.124999", "1.312499"), ("4.125000", "1.312500"),
                            ("4.125001", "1.312501")):
            with self.subTest(window=window, hop=hop):
                self.check(8000, window, hop, compare=window == "4.125000")
        # Binary64 multiplication by the rate can round both ties down.
        self.assertEqual(samples("2.32", 12500, 2), 30)
        self.assertEqual(samples("1.16", 12500, 1), 15)
        self.check(12500, "2.32", "1.16", compare=True)

    def test_unusual_rates_and_common_frame_lengths(self):
        self.check(11003, "23.456789", "7.890123", length=527, compare=True)
        self.check(16000, "25", "10", length=881, compare=True)
        self.check(44100, "25", "5", fft=None, length=1689, compare=True)

    def test_mixed_controls_and_short_crops(self):
        self.check(48000, 1024, "3.125", length=61, compare=True)
        self.check(44100, "10", 23, fft=1024)
        self.check(11025, "40.123456", None)
        self.check(16000, None, "1.500001", fft=128)
        self.check(4294967295, "0.000004", "0.000001")

    def test_rounded_limits(self):
        self.check(1000, "15", "0.5", length=18)
        self.check(1000, "16.999999", "16.499999", length=39)
        # At one hertz both durations are one nanosecond below rejection.
        self.check(1, "65536999.999999", "65536499.999999", length=23)
        self.call("--inspect", "--fft", "auto", "--window-ms", "65536000",
                  "--hop-ms", "65536500", code=2)
        self.source(1000, 31)
        for window, hop in (("14.999999", "1"), ("65537", "1"),
                            ("16", "0.499999"), ("16", "16.500000")):
            with self.subTest(window=window, hop=hop):
                self.call("--inspect", "--fft", "auto", "--window-ms", window,
                          "--hop-ms", hop, code=2)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
