"""Black-box selected-signal export checks with an integer PCM32 oracle."""

import io
from pathlib import Path
import random
import struct
import subprocess
import sys
import tempfile
import unittest
import wave

if __package__:
    from .test_cli import PCM_GUID, chunk, fmt, pcm, read_csv, wav
    from .test_rf64 import rf64
else:
    from test_cli import PCM_GUID, chunk, fmt, pcm, read_csv, wav
    from test_rf64 import rf64


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
LOW, HIGH = -(1 << 31), (1 << 31) - 1


def pcm32(values, valid, divisor=1):
    """Quantize exact signed valid-bit codes or sums of codes without floats."""
    result = []
    for value in values:
        magnitude, remainder = divmod(abs(value) << (32 - valid), divisor)
        magnitude += int(2 * remainder >= divisor)
        code = -magnitude if value < 0 else magnitude
        result.append(max(LOW, min(HIGH, code)))
    return result


class AudioTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="sweepglass audio ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / "source recording.wav"

    def write(self, channels, bits, rate, *, valid=None, mask=None, large=False):
        count = len(channels[0])
        self.assertTrue(all(len(c) == count for c in channels))
        self.rate = rate
        if valid is None and mask is None:
            valid = bits
            spec = fmt(bits, len(channels), rate)
        else:
            valid = bits if valid is None else valid
            extension = struct.pack("<HHI", 22, valid, mask or 0) + PCM_GUID
            spec = fmt(bits, len(channels), rate, tag=0xfffe, extra=extension)
        codes = (x << (bits - valid) for frame in zip(*channels) for x in frame)
        data = pcm(codes, bits)
        header = spec + chunk(b"JUNK", b"ignore me")
        if large:
            body = header + b"data\xff\xff\xff\xff" + data[8:]
            recording = rf64(body, count * len(channels) * (bits // 8), count)
        else:
            recording = wav(header, data)
        self.source.write_bytes(recording)

    def invoke(self, *args, source=None):
        cmd = [BINARY, source or self.source, "--quiet", *args]
        proc = subprocess.run(list(map(str, cmd)), cwd=self.root, capture_output=True, timeout=30)
        self.assertEqual(proc.returncode, 0, f"{proc.args!r}\n{proc.stderr!r}")

    def export(self, expected, *args, source=None):
        with tempfile.TemporaryDirectory(dir=self.root) as tmp:
            target = Path(tmp) / "selected signal.wav"
            self.invoke(*args, "--audio", target, source=source)
            data = target.read_bytes()
        size = 4 * len(expected)
        self.assertEqual(len(data), 44 + size)
        self.assertEqual(struct.unpack("<4sI4s4sIHHIIHH4sI", data[:44]),
                         (b"RIFF", 36 + size, b"WAVE", b"fmt ", 16, 1, 1,
                          self.rate, self.rate * 4, 4, 32, b"data", size))
        with wave.open(io.BytesIO(data), "rb") as stream:
            self.assertEqual(stream.getparams()[:4], (1, 4, self.rate, len(expected)))
            payload = stream.readframes(len(expected))
            self.assertEqual(stream.readframes(1), b"")
        self.assertEqual(len(payload), size)
        for index, ((got,), want) in enumerate(zip(struct.iter_unpack("<i", payload), expected)):
            if got != want:
                self.fail(f"PCM32 sample {index} is {got}, expected {want}")
        return data

    def test_full_precision_depths_unsigned_offset_and_odd_byte_counts(self):
        rng = random.Random(433)
        for bits, rate in ((8, 7999), (16, 44100), (24, 96000), (32, 192001)):
            with self.subTest(bits=bits, rate=rate):
                scale = 1 << (bits - 1)
                x = [-scale, scale - 1, 0, -1, 1, 2, -2, 1 - scale, scale - 2]
                x.extend(rng.randrange(-scale, scale) for _ in range(24))
                self.write([x], bits, rate)
                self.export(pcm32(x, bits))

    def test_left_aligned_precision_and_small_rf64_to_riff(self):
        rng = random.Random(319)
        for bits, valid in ((8, 1), (8, 5), (16, 11), (24, 20), (32, 24), (32, 31)):
            with self.subTest(bits=bits, valid=valid):
                scale = 1 << (valid - 1)
                x = [-scale, 0, -1, scale - 1] + [rng.randrange(-scale, scale) for _ in range(61)]
                expected = pcm32(x, valid)
                self.write([x], bits, 11025, valid=valid, mask=4)
                ordinary = self.export(expected, "--channel", "FC")
                self.write([x], bits, 11025, valid=valid, mask=4, large=True)
                self.assertEqual(self.export(expected, "--channel", 1), ordinary)

    def test_stereo_half_codes_away_from_zero_and_saturation(self):
        pairs = [(HIGH, LOW), (LOW, HIGH), (0, 1), (0, -1), (3, 0), (-3, 0),
                 (5, 0), (-5, 0), (HIGH, HIGH), (LOW, LOW), (LOW + 1, LOW),
                 (HIGH, HIGH - 1), (1, 1), (-1, -1), (0, 0)]
        left, right = zip(*pairs)
        self.write([left, right], 32, 48000)
        mid = pcm32((a + b for a, b in pairs), 32, 2)
        side = pcm32((a - b for a, b in pairs), 32, 2)
        self.assertEqual(mid[:8], [-1, -1, 1, -1, 2, -2, 3, -3])
        self.assertEqual(side[:8], [HIGH, LOW, -1, 1, 2, -2, 3, -3])
        default = self.export(mid)
        self.assertEqual(self.export(mid, "--channel", "mid"), default)
        self.assertEqual(self.export(mid, "--channel", "mix"), default)
        self.export(side, "--channel", "side")
        self.export(left, "--channel", 1)
        self.export(right, "--channel", 2)

    def test_arbitrary_channel_means_and_speaker_masks(self):
        rng = random.Random(732)
        for bits, valid, count in ((24, 20, 3), (32, 32, 3), (32, 32, 6)):
            with self.subTest(bits=bits, valid=valid, channels=count):
                scale = 1 << (valid - 1)
                frames = [[v] + [0] * (count - 1) for v in range(-10, 11)]
                frames += [[-scale] * count, [scale - 1] * count]
                frames += [[rng.randrange(-scale, scale) for _ in range(count)] for _ in range(97)]
                channels = list(zip(*frames))
                self.write(channels, bits, 32000, valid=valid, mask=(1 << count) - 1)
                self.export(pcm32(map(sum, frames), valid, count), "--channel", "mix")
                center = pcm32(channels[2], valid)
                speaker = self.export(center, "--channel", "fC")
                self.assertEqual(self.export(center, "--channel", 3), speaker)
                self.export(pcm32(channels[-1], valid), "--channel", count)

    def test_tiny_crops_keep_exact_length_and_highest_representable_rate(self):
        samples = [127, -128, 4, -1, 0, 1, -6, 13, -83, 127, 0]
        self.write([samples], 8, ((1 << 32) - 1) // 4)
        for first, stop in [(1, 2), (3, 9), (4, 5)]:
            with self.subTest(first=first, stop=stop):
                self.export(pcm32(samples[first:stop], 8), "--start-sample", first,
                            "--end-sample", stop, "--fft", 2048, "--features", "tiny.csv", "--force")
                row, = read_csv(self.root / "tiny.csv")[1]
                self.assertEqual(int(row["valid_samples"]), stop - first)

    def test_crop_includes_unanalyzed_tail_and_ignores_frequency_settings(self):
        # At 44100 Hz these seconds select [4, 135). Four complete windows
        # of 64 at hop 17 cover only the first 115 silent samples.
        tail = [-32768, 32767, -1, 0, 1, 53, -83, 790] * 2
        samples = [32767] * 4 + [0] * 115 + tail + [-32768] * 40
        self.write([samples], 16, 44100)
        expected = pcm32(samples[4:135], 16)
        simple = self.export(expected, "--start-sample", 4, "--end-sample", 135)
        args = ("--start-s", ".00009", "--end-s", ".00305", "--fft", 64, "--hop", 17,
                "--min-hz", 689.0625, "--max-hz", 689.0625, "--floor-db", -1, "--columns", 4)
        names = ("features", "channel-stats", "envelope", "labels", "png")
        flags = [arg for name in names for arg in ("--" + name, name + ".out")]
        self.invoke(*args, *flags)
        prior = {name: (self.root / (name + ".out")).read_bytes() for name in names}
        combined = self.export(expected, *args, *flags, "--force")
        self.assertEqual(combined, simple)
        for name, original in prior.items():
            self.assertEqual((self.root / (name + ".out")).read_bytes(), original, name)
        rows = read_csv(self.root / "features.out")[1]
        self.assertEqual(len(rows), 4)
        self.assertTrue(all(float(row["rms"]) == 0 for row in rows))

    def test_stereo_seek_and_overlap_across_decoder_batches(self):
        # A 64 KiB read fits only 10922 packed stereo frames.
        start, count = 11031, 65613
        end = start + count
        rng = random.Random(496)
        left, right = [[rng.randrange(-524288, 524288) for _ in range(end + 4)] for _ in range(2)]
        for boundary in (10922, 16384, 27307, 65536, count):
            j = start + boundary
            left[j - 1:j + 1] = [-524288, 524287]
            right[j - 1:j + 1] = [524287, -524288]
        self.write([left, right], 24, 48000, valid=20, mask=3)
        expected = pcm32((left[j] - right[j] for j in range(start, end)), 20, 2)
        settings = ("--channel", "side", "--start-sample", start, "--end-sample", end)
        plain = self.export(expected, *settings)
        combined = self.export(expected, *settings, "--fft", 16384, "--hop", 10923,
                               "--stereo", "stereo.csv", "--features", "levels.csv",
                               "--channel-stats", "channels.csv")
        self.assertEqual(plain, combined)

    def test_exact_mono_reanalysis_and_pcm32_round_trip(self):
        rng = random.Random(48)
        left, right = [[rng.randrange(-8388608, 8388608) for _ in range(153)] for _ in range(2)]
        self.write([left, right], 24, 32000)
        expected = pcm32((a - b for a, b in zip(left, right)), 24, 2)
        analysis = ("--fft", 32, "--hop", 13, "--features", "power.csv",
                    "--spectrum", "bins.csv", "--psd", "psd.csv")
        clip = self.export(expected, "--channel", "side", *analysis)
        before = {p: p.read_bytes() for p in self.root.glob("*.csv")}
        mono = self.root / "mono.wav"
        mono.write_bytes(clip)
        again = self.export(expected, *analysis, "--force", source=mono)
        self.assertEqual(again, clip)
        for path, original in before.items():
            self.assertEqual(path.read_bytes(), original, path.name)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
