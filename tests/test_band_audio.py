"""Check band-limited synthesis against direct time-domain cosine kernels."""

from functools import lru_cache
import math
from pathlib import Path
import random
import struct
import subprocess
import sys
import tempfile
import unittest

if __package__:
    from .test_cli import PCM_GUID, fmt, pcm, read_csv, wav
else:
    from test_cli import PCM_GUID, fmt, pcm, read_csv, wav


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
LOW, HIGH = -(1 << 31), (1 << 31) - 1


@lru_cache(maxsize=None)
def response(n, hop, low, high, phase):
    """Direct linear weights from nearby input samples to one output sample.

    At output position t, the within-window indices of all covering frames
    are t % hop, t % hop + hop, ... below n. An input at offset d from t
    shares exactly the frames for which the shifted index is also in range.
    This avoids explicitly constructing frames, spectra or overlap buffers.
    """
    window = [math.sin(math.pi * i / n) ** 2 for i in range(n)]
    positions = range(phase, n, hop)
    energy = math.fsum(window[i] ** 2 for i in positions)
    # Each conjugate pair contributes two cosines, except at DC and Nyquist.
    kernel = [math.fsum((1 if k in (0, n // 2) else 2)
                        * math.cos(math.tau * ((k * d) % n) / n)
                        for k in range(low, high + 1)) / n for d in range(n)]
    weights = []
    for d in range(1 - n, n):
        common = math.fsum(window[i] * window[i + d] for i in positions if 0 <= i + d < n)
        weights.append((d, kernel[d % n] * common / energy))
    return weights


def synthesize(codes, n, hop, low, high, gain=0):
    """Output measured in PCM32 codes before rounding and saturation."""
    scale = 10 ** (gain / 20)
    if (low, high) == (0, n // 2):
        return [scale * x for x in codes]
    return [scale * math.fsum(codes[t + d] * w
                              for d, w in response(n, hop, low, high, t % hop)
                              if 0 <= t + d < len(codes)) for t in range(len(codes))]


def quantize(value):
    code = math.floor(abs(value) + 0.5)
    return max(LOW, min(HIGH, -code if value < 0 else code))


class BandAudioTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="sweepglass band ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / "recording.wav"

    def write(self, values, rate=8000, bits=16, right=None):
        self.rate = rate
        if right is None:
            header = fmt(bits, 1, rate)
        else:
            self.assertEqual(len(values), len(right))
            extension = struct.pack("<HHI", 22, bits, 3) + PCM_GUID
            header = fmt(bits, 2, rate, tag=0xfffe, extra=extension)
            values = (x for pair in zip(values, right) for x in pair)
        self.source.write_bytes(wav(header, pcm(values, bits)))

    def invoke(self, *args):
        cmd = [BINARY, self.source, "--quiet", *args]
        proc = subprocess.run(list(map(str, cmd)), cwd=self.root, capture_output=True, timeout=30)
        self.assertEqual(proc.returncode, 0, f"{proc.args!r}\n{proc.stderr!r}")

    def render(self, codes, n, hop, low, high, *args, gain=None, bounds=None):
        settings = ["--fft", n, "--hop", hop, *args]
        if bounds is None:
            bounds = ("--min-hz", low * self.rate / n, "--max-hz", high * self.rate / n)
        settings.extend(bounds)
        if gain is not None:
            settings.extend(("--band-gain-db", gain))
        with tempfile.TemporaryDirectory(dir=self.root) as temp:
            target = Path(temp) / "band audio.wav"
            self.invoke("--band-audio", target, *settings)
            data = target.read_bytes()
        self.assertEqual(len(data), 44 + 4 * len(codes))
        self.assertEqual(data[:44], wav(fmt(32, 1, self.rate), pcm([0] * len(codes), 32))[:44])
        result = struct.unpack_from(f"<{len(codes)}i", data, 44)
        ideal = synthesize(codes, n, hop, low, high, gain or 0)
        full = (low, high) == (0, n // 2)
        for i, (actual, value) in enumerate(zip(result, ideal)):
            if actual == quantize(value):
                continue
            # Different summation orders can straddle an exact half-code.
            # Only allow that ambiguity in the filtered path.
            if not full and abs(actual - value) <= 0.5001:
                continue
            self.fail(f"sample {i}: got {actual}, expected {quantize(value)} from {value}")
        return result, data

    def test_single_sample_has_exact_bin_multiplicity(self):
        # With a single nonzero selected sample the Hann products cancel.
        # Its response is simply the fraction of retained Fourier coefficients.
        self.write([-32768] * 9 + [16384] + [32767] * 40)
        for low, high, copies in ((0, 0, 1), (8, 8, 1), (3, 3, 2), (0, 4, 9), (1, 7, 14)):
            with self.subTest(low=low, high=high):
                got, _ = self.render([1 << 30], 16, 7, low, high,
                                     "--start-sample", 9, "--end-sample", 10)
                self.assertEqual(got, (copies * (1 << 26),))

    def test_cropped_random_clips_and_non_dividing_odd_hops(self):
        rng = random.Random(885)
        for n, hop, length, low, high in ((16, 1, 2, 1, 2), (16, 8, 5, 3, 3),
                                         (16, 5, 38, 0, 0), (16, 7, 49, 8, 8),
                                         (32, 11, 61, 2, 7), (32, 15, 87, 11, 16),
                                         (64, 17, 119, 0, 9), (64, 31, 128, 1, 31)):
            with self.subTest(n=n, hop=hop, length=length, low=low, high=high):
                x = [rng.randrange(-30000, 30000) for _ in range(length)]
                self.write([32767] * 13 + x + [-32768] * n, rate=44100)
                codes = [v << 16 for v in x]
                cropped, _ = self.render(codes, n, hop, low, high,
                                         "--start-sample", 13, "--end-sample", 13 + length)
                self.write(x, rate=44100)
                self.assertEqual(cropped, self.render(codes, n, hop, low, high)[0])

    def test_keeps_both_hann_shoulders_of_on_bin_tone(self):
        # The quarter-rate tone occupies bins 7 to 9 after windowing.
        # An unrelated DC offset and Nyquist tone lie outside that band.
        wanted = [0, 9000, 0, -9000] * 48
        x = [v + 2000 + (-1) ** i * 5000 for i, v in enumerate(wanted)]
        self.write(x)
        got, _ = self.render([v << 16 for v in x], 32, 13, 7, 9,
                             bounds=("--min-hz", 1700, "--max-hz", 2380))
        self.assertEqual(got[32:-32], tuple(v << 16 for v in wanted[32:-32]))

    def test_complementary_masks_reconstruct_both_ends(self):
        rng = random.Random(111)
        x = [rng.randrange(-5100, 5100) for _ in range(119)]
        x[0], x[-1] = 7000, -7000
        self.write(x)
        codes = [v << 16 for v in x]
        for split in (0, 5, 15):
            with self.subTest(split=split):
                a, _ = self.render(codes, 32, 11, 0, split, bounds=("--max-hz", split * 250))
                b, _ = self.render(codes, 32, 11, split + 1, 16,
                                   bounds=("--min-hz", (split + 1) * 250))
                self.assertLessEqual(max(abs(y + z - v) for y, z, v in zip(a, b, codes)), 1)

    def test_attenuation_precedes_clipping_and_preserves_sign(self):
        # A sharp level change creates low-pass overshoot of both signs.
        x = ([32767] * 48 + [-32768] * 48) * 2
        self.write(x)
        codes = [v << 16 for v in x]
        ideal = synthesize(codes, 32, 9, 0, 6)
        self.assertGreater(max(ideal), HIGH * 1.05)
        self.assertLess(min(ideal), LOW * 1.05)
        clipped, _ = self.render(codes, 32, 9, 0, 6)
        self.assertEqual((min(clipped), max(clipped)), (LOW, HIGH))
        for gain in (-6.25, -33, -120):
            with self.subTest(gain=gain):
                got, _ = self.render(codes, 32, 9, 0, 6, gain=gain)
                self.assertGreater(max(got), HIGH * 10 ** (gain / 20))
                self.assertLess(min(got), LOW * 10 ** (gain / 20))

    def test_summary_reports_actual_clipping_and_planned_windows(self):
        x = ([32767] * 48 + [-32768] * 48) * 2
        self.write(x)
        codes = [v << 16 for v in x]
        for gain in (0, -6):
            ideal = synthesize(codes, 32, 9, 0, 6, gain)
            clips = sum(v <= LOW - .5 or v >= HIGH + .5 for v in ideal)
            self.assertEqual(clips > 0, gain == 0)
            cmd = [BINARY, self.source, "--fft", "32", "--hop", "9", "--max-hz", "1500",
                   "--band-audio", self.root / "out.wav", "--band-gain-db", str(gain), "--force"]
            report = subprocess.check_output(cmd, text=True, timeout=10)
            self.assertIn(f"25 synthesis frames, {clips} clipped samples", report)

    def test_full_band_matches_unfiltered_audio_even_at_half_codes(self):
        pairs = [(HIGH, LOW), (LOW, HIGH), (3, 0), (-3, 0), (-1, 0), (0, 1), (0, 0)] * 8
        left, right = zip(*pairs)
        self.write(left, bits=32, right=right)
        for channel, sign in (("side", -1), ("mid", 1)):
            with self.subTest(channel=channel):
                codes = [(a + sign * b) / 2 for a, b in pairs]
                clean = self.root / f"{channel}.wav"
                _, result = self.render(codes, 32, 13, 0, 16, "--channel", channel,
                                        "--audio", clean, bounds=())
                self.assertEqual(result, clean.read_bytes())
                _, explicit = self.render(codes, 32, 16, 0, 16, "--channel", channel, gain=0)
                self.assertEqual(explicit, result)
                self.render(codes, 32, 13, 0, 16, "--channel", channel, gain=-12.25)

    def test_stereo_channels_mix_and_speaker_views(self):
        rng = random.Random(620)
        a, b = [[rng.randrange(-7000000, 7000000) for _ in range(81)] for _ in range(2)]
        self.write(a, rate=48000, bits=24, right=b)
        mid = [(x + y) << 7 for x, y in zip(a, b)]
        side = [(x - y) << 7 for x, y in zip(a, b)]
        right = [y << 8 for y in b]
        mixes = {}
        for channel, codes in (("mix", mid), ("mid", mid), ("side", side), ("FR", right), (2, right)):
            with self.subTest(channel=channel):
                mixes[channel] = self.render(codes, 16, 5, 1, 6, "--channel", channel, gain=-2.5)[1]
        self.assertEqual(mixes["mix"], mixes["mid"])
        self.assertEqual(mixes["FR"], mixes[2])

    def test_unanalyzed_tail_and_coexported_tables(self):
        # The final eight samples lie past the last ordinary analysis frame.
        # A separate synthesis grid must still cover the entire selected clip.
        selected = [0] * (32 + 3 * 9) + [120, -110, 40, 3, 1, -5, 0, 70]
        self.write([127] * 7 + selected + [-128] * 16, bits=8)
        crop = ("--start-sample", 7, "--end-sample", 7 + len(selected))
        outputs = ("--features", "frames", "--spectrum", "bins", "--audio", "dry.wav",
                   "--envelope", "columns", "--channel-stats", "stats")
        self.invoke(*crop, "--fft", 32, "--hop", 9, "--min-hz", 500, "--max-hz", 1500, *outputs)
        before = {name: (self.root / name).read_bytes() for name in outputs[1::2]}
        frames = read_csv(self.root / "frames")[1]
        self.assertEqual(len(frames), 4)
        self.assertTrue(all(float(row["rms"]) == 0 for row in frames))
        codes = [v << 24 for v in selected]
        got, data = self.render(codes, 32, 9, 2, 6, *crop, *outputs, "--force")
        self.assertTrue(any(got[-8:]))
        self.assertEqual(self.render(codes, 32, 9, 2, 6, *crop)[1], data)
        for name, prior in before.items():
            self.assertEqual((self.root / name).read_bytes(), prior, name)

    def test_long_stream_preserves_hop_phase_across_read_boundaries(self):
        first, count = 31, 32809
        left = [0] * (count + first + 17)
        right = [0] * len(left)
        for i in (0, 8191, 8192, 16383, 16384, 32767, 32768, count - 1):
            left[first + i] = HIGH - i
            right[first + i] = LOW + 2 * i
        self.write(left, bits=32, right=right)
        codes = [(left[i] - right[i]) / 2 for i in range(first, first + count)]
        self.render(codes, 16, 7, 2, 5, "--channel", "side",
                    "--start-sample", first, "--end-sample", first + count)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
