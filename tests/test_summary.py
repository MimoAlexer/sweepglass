"""Independently derive signal statistics, Welch descriptors and RMS peaks."""

import csv
import json
import math
from pathlib import Path
import random
from statistics import fmean
import struct
import subprocess
import sys
import tempfile
import unittest
import wave


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"


def db(value):
    return 20 * math.log10(value) if value else None


def signal_stats(x, start):
    avg = fmean(x)
    rms = math.sqrt(fmean(v * v for v in x))
    peak = max(map(abs, x))
    return dict(minimum=min(x), maximum=max(x), dc_offset=avg, rms=rms, rms_dbfs=db(rms),
                ac_rms=math.sqrt(fmean((v - avg)**2 for v in x)), peak=peak, peak_dbfs=db(peak),
                peak_sample=start + next(i for i, v in enumerate(x) if abs(v) == peak),
                zero_samples=x.count(0), crest_db=db(peak / rms) if rms else None)


def band_stats(powers, first, last, step):
    p = powers[first:last + 1]
    total = math.fsum(p)
    rms = math.sqrt(total)
    result = dict(first_bin=first, last_bin=last, mean_power=total, rms=rms, rms_dbfs=db(rms),
                  centroid_hz=None, bandwidth_hz=None, rolloff_hz=None, flatness=None)
    if total:
        frequencies = [k * step for k in range(first, last + 1)]
        center = math.fsum(f * v for f, v in zip(frequencies, p)) / total
        variance = math.fsum((f - center)**2 * v for f, v in zip(frequencies, p)) / total
        cumulative = 0.
        for rolloff, v in zip(frequencies, p):
            cumulative += v
            if cumulative >= .85 * total:
                break
        flatness = math.exp(fmean(map(math.log, p))) / fmean(p) if min(p) > 0 else 0.
        result.update(centroid_hz=center, bandwidth_hz=math.sqrt(variance),
                      rolloff_hz=rolloff, flatness=flatness)
    return result


def maxima(amplitudes, first, last, floor, top):
    # Merge mathematically equal adjacent bins for endpoint tone fixtures.
    groups = []
    for k, a in enumerate(amplitudes):
        if groups and math.isclose(a, amplitudes[k - 1], rel_tol=2e-14):
            groups[-1].append(k)
        else:
            groups.append([k])
    peaks = []
    for group in groups:
        left, right = group[0], group[-1]
        k = right if left and right == len(amplitudes) - 1 else left
        if not first <= k <= last or amplitudes[k] < 10 ** (floor / 20):
            continue
        if left and amplitudes[left - 1] >= amplitudes[left]:
            continue
        if right + 1 < len(amplitudes) and amplitudes[right + 1] >= amplitudes[right]:
            continue
        peaks.append(k)
    return sorted(peaks, key=lambda k: (-amplitudes[k], k))[:top]


def transform(x, m, n, hop):
    w = [math.sin(math.pi * j / m)**2 for j in range(m)]
    gain, energy = math.fsum(w), math.fsum(v * v for v in w)
    basis = [complex(math.cos(math.tau * j / n), -math.sin(math.tau * j / n)) for j in range(n)]
    basis[::n // 4] = [1, -1j, -1, 1j]
    frames = [[s * v for s, v in zip(x[i:i + m], w)]
              for i in range(0, max(1, len(x) - m + 1), hop)]
    power, amplitude, highest = [], [], []
    for k in range(n // 2 + 1):
        norm2 = []
        for frame in frames:
            z = [s * basis[(k * j) % n] for j, s in enumerate(frame)]
            norm2.append(math.fsum(v.real for v in z)**2 + math.fsum(v.imag for v in z)**2)
        copies = 1 if k in (0, n // 2) else 2
        power.append(copies * fmean(norm2) / (n * energy))
        amplitude.append(copies * math.sqrt(fmean(norm2)) / gain)
        highest.append((norm2.index(max(norm2)), copies * math.sqrt(max(norm2)) / gain))
    return len(frames), power, amplitude, highest


def invalid_number(token):
    raise ValueError("Non-finite JSON value " + token)


class SummaryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="sweepglass summary ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / "input.wav"

    def fields(self, actual, expected):
        for key, value in expected.items():
            found = actual[key]
            if isinstance(value, float):
                self.assertIn(type(found), (float, int), key)
                self.assertTrue(math.isclose(value, found, rel_tol=2e-10, abs_tol=1e-11),
                                (key, found, value))
            else:
                self.assertEqual(found, value, key)

    def check(self, left, *, right=None, channel="mix", rate=8192, start=0, end=None, m=32,
              n=32, hop=11, band=None, top=5, floor=-90):
        end = len(left) if end is None else end
        raw, selected = left, left
        if right is not None:
            raw = [v for pair in zip(left, right) for v in pair]
            sign = -1 if channel == "side" else 1
            selected = right if channel == 2 else [(a + sign * b) / 2 for a, b in zip(left, right)]
        x = [v / 32768 for v in selected[start:end]]
        with wave.open(str(self.source), "wb") as file:
            file.setparams((2 if right is not None else 1, 2, rate, len(left), "NONE", "pcm"))
            file.writeframes(struct.pack(f"<{len(raw)}h", *raw))
        step = rate / n
        first, last = band or (0, n // 2)
        args = [BINARY, self.source, "--summary", "--window", m, "--fft", n, "--hop", hop,
                "--start-sample", start, "--end-sample", end, "--channel", channel,
                "--top", top, "--floor-db", floor]
        if band is not None:
            args.extend(["--min-hz", first * step, "--max-hz", last * step])

        def run(*options):
            result = subprocess.run(list(map(str, [*args, *options])), cwd=self.root,
                                    capture_output=True, timeout=20)
            self.assertEqual(result.returncode, 0, f"{result.args!r}\n{result.stderr!r}")
            return json.loads(result.stdout, parse_constant=invalid_number)

        doc = run()
        together = run("--features", "frames.csv", "--psd", "power.csv",
                       "--peaks", "peaks.csv", "--force")
        self.assertEqual(doc, together)
        frames, powers, amplitudes, highest = transform(x, m, n, hop)
        stop = (frames - 1) * hop + m
        self.fields(doc, dict(sample_rate_hz=rate, channel=str(channel)))
        self.fields(doc["selection"], dict(start_sample=start, end_sample_exclusive=end,
                                           samples=len(x)))
        self.fields(doc["stft"], dict(window_samples=m, fft=n, hop=hop, frames=frames,
                                      ignored_tail_samples=max(0, len(x) - stop),
                                      padded_samples=max(0, m - len(x))))
        self.fields(doc["signal"], signal_stats(x, start))
        self.fields(doc["band"], band_stats(powers, first, last, step))
        with (self.root / "power.csv").open(newline="", encoding="ascii") as file:
            integral = math.fsum(float(row["mean_power"]) for row in csv.DictReader(file))
        self.fields(doc["band"], dict(mean_power=integral))
        indices = maxima(amplitudes, first, last, floor, top)
        self.assertEqual([row["bin"] for row in doc["peaks"]], indices)
        for rank, (row, k) in enumerate(zip(doc["peaks"], indices), 1):
            frame, peak = highest[k]
            self.fields(row, dict(rank=rank, bin=k, frequency_hz=k * step,
                                  rms_amplitude=amplitudes[k], dbfs=db(amplitudes[k]),
                                  max_amplitude=peak, max_frame=frame,
                                  max_time_s=(start + frame * hop + m // 2) / rate))
        return doc

    def test_rms_ranking_silent_frame_and_louder_unused_tail(self):
        a = [0, 16384, 0, -16384] * 16
        b = [round(19660 * math.cos(math.tau * 8 * j / 64)) for j in range(64)]
        x = [17000] * 13 + a + b + a + [0] * 64 + [-32768, 32767, 0, -32768]
        for top, floor, bins in ((5, -50, [16, 8]), (1, -50, [16]),
                                 (5, -10, [16]), (5, -8, [])):
            with self.subTest(top=top, floor=floor):
                doc = self.check(x, start=13, m=64, n=64, hop=64, top=top, floor=floor)
                self.assertEqual(doc["signal"]["peak_sample"], 269)
                self.assertEqual([p["bin"] for p in doc["peaks"]], bins)
                if bins:
                    self.assertEqual(doc["peaks"][0]["max_frame"], 0)
                    self.assertAlmostEqual(doc["peaks"][0]["rms_amplitude"], .5 / math.sqrt(2))

    def test_analytical_endpoints_and_cropped_hann_shoulder(self):
        for x, k in (([8192] * 64, 0), ([8192, -8192] * 32, 16)):
            with self.subTest(bin=k):
                doc = self.check(x, hop=32)
                self.assertEqual([p["bin"] for p in doc["peaks"]], [k])
                self.assertAlmostEqual(doc["band"]["mean_power"], .25**2)
        doc = self.check([0, 16384, 0, -16384] * 16, m=64, n=64, hop=64, band=(15, 15))
        self.assertEqual(doc["peaks"], [])
        self.assertAlmostEqual(doc["band"]["flatness"], 1.)

    def test_direct_stereo_overlapping_crops(self):
        rng = random.Random(124)
        left, right = [[rng.randrange(-26000, 26000) for _ in range(139)] for _ in range(2)]
        for channel in ("mix", "side", 2):
            with self.subTest(channel=channel):
                self.check(left, right=right, channel=channel, n=64, rate=11003,
                           start=9, end=121, band=(3, 26), top=3)

    def test_short_window_and_dense_frequency_grid(self):
        rng = random.Random(712)
        x = [rng.randrange(-31000, 31000) for _ in range(79)]
        self.check(x, m=64, n=128, hop=17, start=11, end=18, rate=44100)
        self.check(x, m=16, n=4096, hop=7, start=13, end=73, rate=48000)

    def test_silence_and_signal_outside_analyzed_samples(self):
        for x in ([0] * 72, [0] * 64 + [-24576, 0, 24576], [-8192]):
            with self.subTest(samples=len(x)):
                doc = self.check([1234] * 5 + x, start=5, hop=32)
                self.assertEqual(doc["peaks"], [])
                self.assertIsNone(doc["band"]["rms_dbfs"])
                self.assertEqual(doc["signal"]["peak_dbfs"] is None, not any(x))


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
