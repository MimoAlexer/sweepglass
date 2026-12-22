"""End-to-end CLI tests for band-limited PCM export, independent of FFT code."""

import math
import os
from pathlib import Path
import random
import struct
import subprocess
import sys
import tempfile
import unittest
import wave


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
RATE, FFT = 16384, 256
SCALE = 1 << 31
START = 37
STOP = START + 10 * FFT + 29
BAND = ("--min-hz", 512, "--max-hz", 1920)
SELECTION = ("--start-sample", START, "--end-sample", STOP)
PEERS = ("audio", "channel-stats", "envelope", "waveform", "png", "plot", "peaks",
         "tracks", "features", "spectrum", "psd", "stereo", "pitch", "events", "labels")


def tone(i, hz, phase=0):
    return math.sin(math.tau * hz * i / RATE + phase)


def wanted(i):
    return .25 * tone(i, 768) + .125 * tone(i, 1536, math.pi / 2)


def signal(i):
    return round(SCALE * (wanted(i) + .0625 * tone(i, 4352)))


class BandAudioCliTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="sweepglass band audio ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "tones.wav"
        self.band = self.root / "selected band.wav"
        self.raw = self.root / "unfiltered.wav"
        self.write(b"".join(struct.pack("<i", signal(i)) for i in range(STOP + 64)))

    def write(self, pcm, channels=1, width=4, rate=RATE):
        with wave.open(str(self.source), "wb") as audio:
            audio.setnchannels(channels)
            audio.setsampwidth(width)
            audio.setframerate(rate)
            audio.writeframes(pcm)

    def snapshot(self):
        return {p.name: (p.lstat().st_ino, p.lstat().st_mode,
                         os.readlink(p) if p.is_symlink() else p.read_bytes())
                for p in self.root.iterdir()}

    def invoke(self, *args, code=0):
        before = self.snapshot() if code else None
        cmd = [BINARY, self.source, *args]
        result = subprocess.run(list(map(str, cmd)), cwd=self.root, timeout=12,
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, code, f"{cmd!r}\n{result.stderr}")
        if code or "--quiet" in args:
            self.assertEqual(result.stdout, "")
        if code:
            self.assertEqual(self.snapshot(), before)
            self.assertIn("sweepglass:", result.stderr)
            self.assertNotIn(".sweepglass-", result.stderr)
        else:
            self.assertEqual(result.stderr, "")
        return result.stdout

    def samples(self, count, rate=RATE):
        with wave.open(str(self.band), "rb") as stream:
            self.assertEqual((stream.getnchannels(), stream.getsampwidth(), stream.getframerate(),
                              stream.getnframes(), stream.getcomptype()), (1, 4, rate, count, "NONE"))
            return struct.unpack("<" + str(count) + "i", stream.readframes(count))

    def test_unity_full_band_matches_source_and_plain_audio_through_tails(self):
        # Include both rails and the least significant PCM32 bits even at the
        # selection edges, where a single unnormalized Hann would lose data.
        rng = random.Random(428)
        data = [rng.randrange(-SCALE, SCALE) for _ in range(1024)]
        data[START:START+6] = [SCALE - 1, -SCALE, -1, 0, 1, -7]
        for count, hop in ((1, 128), (41, 85), (256, 1), (737, 128), (781, 85)):
            with self.subTest(samples=count, hop=hop):
                stop = START + count
                data[stop - 1] = SCALE - 1
                self.write(struct.pack("<1024i", *data))
                settings = ("--fft", FFT, "--hop", hop, "--start-sample", START,
                            "--end-sample", stop, "--quiet", "--force")
                self.invoke(*settings, "--audio", self.raw, "--band-audio", self.band)
                self.assertEqual(self.band.read_bytes(), self.raw.read_bytes())
                self.assertEqual(self.samples(count), tuple(data[START:stop]))
                self.invoke(*settings, "--band-audio", self.band, "--band-gain-db", 0,
                            "--min-hz", 0, "--max-hz", RATE // 2)
                self.assertEqual(self.band.read_bytes(), self.raw.read_bytes())

    def test_two_harmonics_keep_amplitude_and_phase_while_far_tone_is_removed(self):
        # Each stationary tone and the adjacent Hann bins are entirely inside
        # or outside BAND. Away from both selection edges we can compare the
        # result to the analytic two-tone waveform directly, without an FFT.
        interior = range(FFT, 9 * FFT)
        for hop, db in ((128, None), (85, None), (85, -6), (128, -120)):
            with self.subTest(hop=hop, gain_db=db):
                gain = 1 if db is None else 10 ** (db / 20)
                gain_arg = () if db is None else ("--band-gain-db", db)
                self.invoke(*SELECTION, *BAND, "--fft", FFT, "--hop", hop, *gain_arg,
                            "--floor-db", -1, "--top", 1, "--band-audio", self.band,
                            "--quiet", "--force")
                samples = self.samples(STOP - START)
                largest_error = max(abs(samples[j] / SCALE - gain * wanted(START + j))
                                    for j in interior)
                self.assertLess(largest_error, 2e-9)
                # Verify the unwanted input component independently in both
                # quadratures over eight complete transform periods.
                projections = [2 * math.fsum(samples[j] / SCALE * tone(START + j, 4352, phase)
                                             for j in interior) / len(interior)
                               for phase in (0, math.pi / 2)]
                self.assertLess(math.hypot(*projections), 2e-9)

    def test_short_selection_ignores_audio_just_outside_both_edges(self):
        start, end = 300, 339
        reference = None
        for outside in (0, SCALE - 1):
            pcm = [signal(i) if start <= i < end else outside * (-1 if i % 2 else 1)
                   for i in range(640)]
            self.write(struct.pack("<640i", *pcm))
            self.invoke("--start-sample", start, "--end-sample", end, "--fft", FFT,
                        "--hop", 85, *BAND, "--band-audio", self.band, "--force", "--quiet")
            values = self.samples(end - start)
            self.assertGreater(max(map(abs, values)), SCALE // 100)
            if reference is not None:
                self.assertEqual(values, reference)
            reference = values

    def test_filter_and_gain_do_not_change_analysis_or_plain_audio(self):
        self.write(b"".join(struct.pack("<ii", signal(i), -signal(i))
                            for i in range(STOP + 64)), channels=2)
        common = (*SELECTION, *BAND, "--fft", FFT, "--hop", 85, "--channel", "side", "--quiet")
        filtered = ("--band-audio", self.band, "--band-gain-db", -9)
        self.invoke(*common, *filtered)
        expected = self.band.read_bytes()
        self.band.unlink()
        paths = {name: self.root / ("result." + name) for name in PEERS}
        paths["audio"] = self.raw
        targets = [x for name, path in paths.items() for x in ("--" + name, path)]
        options = (*common, *targets, "--columns", 21, "--max-width", 12, "--max-height", 8,
                   "--mark-events", "--event-db", -30, "--refine", "--top", 3,
                   "--overlay-tracks", 2, "--log-frequency", "--floor-db", -42)
        self.invoke(*options)
        baseline = {name: path.read_bytes() for name, path in paths.items()}
        self.assertNotEqual(expected, baseline["audio"])
        for path in paths.values():
            path.unlink()
        self.invoke(*options, *filtered)
        self.assertEqual(self.band.read_bytes(), expected)
        for name, path in paths.items():
            self.assertEqual(path.read_bytes(), baseline[name], name)
        self.assertEqual(set(self.root.iterdir()), {self.source, self.band, *paths.values()})

    def test_option_dependencies_hop_limit_and_gain_range(self):
        help_text = subprocess.check_output([BINARY, "--help"], text=True, timeout=10)
        self.assertIn("--band-audio", help_text)
        self.assertIn("--band-gain-db", help_text)
        # Larger hops remain legal for other exports.
        self.invoke("--fft", FFT, "--hop", FFT, "--audio", self.raw, "--quiet")
        self.band.write_bytes(b"previous band")
        for flags in (("--band-audio",), ("--band-audio", ""),
                      ("--band-audio", "first", "--band-audio", "second"),
                      ("--band-audio", self.band, "--inspect"),
                      ("--audio", self.raw, "--band-gain-db", 0),
                      ("--inspect", "--band-gain-db", 0),
                      ("--band-audio", self.band, "--band-gain-db"),
                      ("--band-audio", self.band, "--band-gain-db", -3, "--band-gain-db", -4)):
            with self.subTest(options=flags):
                self.invoke(*flags, code=2)
        exports = ("--audio", self.raw, "--band-audio", self.band, "--force", "--quiet")
        for hop in (FFT // 2 + 1, FFT):
            with self.subTest(hop=hop):
                self.invoke(*exports, "--fft", FFT, "--hop", hop, code=2)
        for gain in ("1e-10", "-120.00001", "inf", "nan", "-10dB", "0x1"):
            with self.subTest(gain=gain):
                self.invoke(*exports, "--band-gain-db", gain, code=2)

    def test_sibling_outputs_cannot_alias_or_replace_input(self):
        self.band.write_bytes(b"old filtered audio")
        self.raw.write_bytes(b"old plain audio")
        self.invoke("--band-audio", self.band, "--peaks", "new.csv", "--quiet", code=1)
        self.invoke("--force", "--band-audio", self.source, "--audio", self.raw, code=1)
        self.invoke("--force", "--audio", self.raw, "--band-audio", "./" + self.raw.name, code=1)
        self.invoke("--force", "--audio", self.raw, "--band-audio", "missing/band.wav", code=1)
        self.invoke("--force", "--band-audio", "same", "--spectrum", "./same", code=1)
        self.band.unlink()
        try:
            os.link(self.raw, self.band)
        except (OSError, NotImplementedError) as error:
            self.skipTest(f"hard links unavailable: {error}")
        self.invoke("--force", "--audio", self.raw, "--band-audio", self.band, code=1)

    def test_pcm32_byte_rate_boundary_with_a_real_band_filter(self):
        # The mono PCM8 input is valid on both sides of the PCM32 output bound.
        max_rate = ((1 << 32) - 1) // 4
        source = bytes([192, 128, 64, 128]) * 64
        options = ("--fft", 64, "--hop", 29, "--min-hz", 200000000,
                   "--max-hz", 330000000, "--band-audio", self.band)
        self.write(source, width=1, rate=max_rate)
        summary = self.invoke(*options)
        self.assertIn(self.band.name, summary)
        self.samples(len(source), max_rate)
        self.write(source, width=1, rate=max_rate + 1)
        self.invoke(*options, "--peaks", "other.csv", "--force", "--quiet", code=2)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
