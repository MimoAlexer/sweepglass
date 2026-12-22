"""Verify persisted summary bytes and independent time and frequency statistics."""

import json
import math
from pathlib import Path
import random
import subprocess
import sys
import tempfile
import unittest

if __package__:
    from . import test_cli as audio
    from . import test_summary as reference
else:
    import test_cli as audio
    import test_summary as reference


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
RATE, START = 16000, 23


class SummaryFileTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="sweepglass summary file ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def run_cli(self, *args):
        cmd = [BINARY, "in.wav", *args]
        result = subprocess.run(list(map(str, cmd)), cwd=self.root, capture_output=True, timeout=20)
        self.assertEqual(result.returncode, 0, (cmd, result.stderr))
        return result.stdout

    def fields(self, obj, expected):
        for key, value in expected.items():
            if isinstance(value, float):
                self.assertTrue(math.isclose(obj[key], value, abs_tol=1e-11, rel_tol=2e-10),
                                (key, obj[key], value))
            else:
                self.assertEqual(obj[key], value, key)

    def check(self, samples, *, m=400, n=512, hop=159, band=None):
        source = [23000]*START + samples + [30000]*m
        interleaved = [s for v in source for s in (v, -v)]
        (self.root / "in.wav").write_bytes(audio.wav(audio.fmt(16, 2, RATE),
                                                     audio.pcm(interleaved)))
        end = START + len(samples)
        step = RATE / n
        first, last = band or (0, n//2)
        shared = ["--start-sample", START, "--end-sample", end, "--channel", "side",
                  "--top", 3, "--floor-db", -50]
        if band:
            shared += ["--min-hz", first * step, "--max-hz", last * step]
        counts = ["--window", m, "--fft", n, "--hop", hop]
        # At 16 kHz an integer number of samples is an exact multiple of 1/16 ms.
        durations = ["--window-ms", m/16, "--hop-ms", hop/16, "--fft", "auto"]
        stdout = self.run_cli(*shared, *counts, "--summary")
        self.run_cli(*shared, *counts, "--summary-file", "only.json")
        combined = self.run_cli(*shared, *durations, "--summary-file", "both.json",
                                "--summary", "--features", "frames.csv")
        self.assertEqual(combined, stdout)
        self.assertEqual((self.root / "only.json").read_bytes(), stdout)
        stored = (self.root / "both.json").read_bytes()
        self.assertEqual(stored, stdout)
        doc = json.loads(stored, parse_constant=reference.invalid_number)

        x = [v/32768 for v in samples]
        count, powers, amplitudes, highest = reference.transform(x, m, n, hop)
        self.fields(doc, dict(channel="side", sample_rate_hz=RATE))
        self.fields(doc["selection"], dict(start_sample=START, end_sample_exclusive=end,
                                           samples=len(samples)))
        self.fields(doc["stft"], dict(window_samples=m, fft=n, hop=hop, frames=count,
                                      ignored_tail_samples=max(0, len(x) - (count-1)*hop - m),
                                      padded_samples=max(0, m - len(x))))
        self.fields(doc["signal"], reference.signal_stats(x, START))
        self.fields(doc["band"], reference.band_stats(powers, first, last, step))
        peaks = reference.maxima(amplitudes, first, last, -50, 3)
        self.assertEqual([p["bin"] for p in doc["peaks"]], peaks)
        for rank, (p, k) in enumerate(zip(doc["peaks"], peaks), 1):
            frame, peak = highest[k]
            self.fields(p, dict(rank=rank, frequency_hz=k*step, max_frame=frame,
                                rms_amplitude=amplitudes[k], dbfs=reference.db(amplitudes[k]),
                                max_amplitude=peak, max_time_s=(START + frame*hop + m//2)/RATE))
        _, rows = audio.read_csv(self.root / "frames.csv")
        self.assertEqual([int(row["start_sample"]) for row in rows],
                         [START + j*hop for j in range(count)])
        return doc

    def test_filtered_25_ms_frames_and_louder_unused_tail(self):
        rng = random.Random(781)
        x = [round((9000 + 9*j)*math.sin(math.tau*23.25*j/512)
                   + 5500*math.cos(math.tau*41.75*j/512) + rng.randint(-500, 500))
             for j in range(775)]
        x[-1] = -32767
        doc = self.check(x, band=(9, 50))
        self.assertEqual(doc["signal"]["peak_sample"], START + len(x) - 1)
        self.assertEqual([p["bin"] for p in doc["peaks"][:2]], [23, 42])

    def test_short_crop_with_padding(self):
        doc = self.check([round(14700*math.cos(.4*j)) for j in range(83)])
        self.assertEqual(doc["stft"]["padded_samples"], 317)
        self.assertTrue(doc["peaks"])

    def test_constant_at_dc_only(self):
        doc = self.check([8192]*87, m=32, n=32, hop=13, band=(0, 0))
        self.assertAlmostEqual(doc["band"]["mean_power"], 1/24)
        self.assertEqual([p["bin"] for p in doc["peaks"]], [0])

    def test_zero_energy_uses_json_nulls(self):
        doc = self.check([0]*7, m=30, n=32, hop=11)
        self.assertIsNone(doc["band"]["centroid_hz"])
        self.assertIsNone(doc["signal"]["crest_db"])
        self.assertEqual(doc["peaks"], [])


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
