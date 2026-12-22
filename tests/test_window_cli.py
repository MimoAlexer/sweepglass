"""CLI integration for independent Hann-window and FFT lengths."""

import base64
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
import wave
import xml.etree.ElementTree as ET


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
RATE, M, N = 16384, 256, 1024
START, STOP = 37, 2708
CROP = ("--start-sample", START, "--end-sample", STOP, "--channel", 1)
PADDED = ("--window", M, "--fft", N)
FORMATS = ("png", "plot", "peaks", "tracks", "events", "labels", "pitch", "features",
           "spectrum", "stereo", "channel-stats", "psd", "coherence", "waveform",
           "envelope", "audio", "band-audio")


def rows(data):
    return list(csv.DictReader(io.StringIO(data.decode("ascii"))))


class WindowCliTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="sweepglass window CLI ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "two bursts.wav"
        pcm = bytearray()
        for j in range(2873):
            left = round(16384 * math.cos(math.tau * j / 16)) if 192 <= j < 950 or j >= 1640 else 0
            right = round(7000 * math.sin(math.tau * j / 8))
            pcm.extend(struct.pack("<hh", left, right))
        self.write(pcm, 2)

    def write(self, pcm, channels):
        with wave.open(str(self.source), "wb") as out:
            out.setnchannels(channels)
            out.setsampwidth(2)
            out.setframerate(RATE)
            out.writeframes(pcm)

    def snapshot(self):
        return {p.name: (p.stat().st_ino, p.read_bytes()) for p in self.root.iterdir()}

    def invoke(self, *args, code=0):
        before = self.snapshot() if code or "--inspect" in args else None
        command = [BINARY, self.source, *args]
        p = subprocess.run(list(map(str, command)), cwd=self.root, timeout=15,
                           capture_output=True, text=True)
        self.assertEqual(p.returncode, code, f"{command!r}\n{p.stderr}")
        if before is not None:
            self.assertEqual(self.snapshot(), before)
        if code or "--quiet" in args:
            self.assertEqual(p.stdout, "")
        if code:
            self.assertIn("sweepglass:", p.stderr)
        else:
            self.assertEqual(p.stderr, "")
        return p.stdout

    def plan(self, *args):
        return json.loads(self.invoke("--inspect", *args))

    def export(self, formats, *args):
        with tempfile.TemporaryDirectory(dir=self.root) as temp:
            targets = {name: Path(temp) / name for name in formats}
            flags = [item for name, path in targets.items() for item in ("--" + name, path)]
            self.invoke(*args, *flags, "--quiet")
            return {name: path.read_bytes() for name, path in targets.items()}

    def test_plan_distinguishes_required_samples_and_transform_bins(self):
        self.assertIn("--window", subprocess.check_output([BINARY, "--help"], text=True, timeout=10))
        self.assertEqual(self.plan("--fft", M), self.plan("--fft", M, "--window", M))
        self.assertEqual(self.plan("--window", M)["stft"]["fft"], 2048)
        for m, n in ((16, 16), (16, 65536), (M, N), (65536, 65536)):
            with self.subTest(window=m, fft=n):
                plan = self.plan(*CROP, "--fft", n, "--window", m)
                stft = plan["stft"]
                length = STOP - START
                hop = m // 4
                frames = 1 + max(length - m, 0) // hop
                self.assertEqual(stft["window"], "periodic_hann")
                self.assertEqual(stft["window_samples"], m)
                self.assertEqual(stft["fft"], n)
                self.assertEqual(stft["hop"], hop)
                self.assertEqual(stft["zero_padding_per_frame"], n - m)
                self.assertEqual(stft["padded_samples"], max(m - length, 0))
                self.assertEqual(stft["ignored_tail_samples"], max(length - m, 0) % hop)
                self.assertEqual(stft["frames"], frames)
                self.assertEqual(stft["bins"], n // 2 + 1)
                self.assertEqual(stft["bin_hz"], RATE / n)
                self.assertEqual(stft["first_center_s"], (START + m // 2) / RATE)
                self.assertEqual(stft["last_center_s"], (START + (frames - 1)*hop + m//2) / RATE)
                for key in ("feature_rows", "pitch_rows", "stereo_rows", "delay_rows"):
                    self.assertEqual(plan["csv"][key], frames)
                self.assertEqual(plan["csv"]["spectrum_rows"], frames * (n // 2 + 1))
                for key in ("psd_rows", "coherence_rows"):
                    self.assertEqual(plan["csv"][key], n // 2 + 1)

    def test_explicit_equal_lengths_leave_every_export_byte_identical(self):
        options = (*CROP, "--fft", M, "--hop", 49, "--refine", "--top", 3,
                   "--overlay-tracks", 1, "--columns", 31, "--mark-events", "--event-db", -22)
        old = self.export(FORMATS, *options)
        explicit = self.export(FORMATS, "--window", M, *options)
        for name in FORMATS:
            self.assertEqual(explicit[name], old[name], name)

    def test_zero_padding_preserves_time_domain_and_event_timing(self):
        stable = ("pitch", "stereo", "channel-stats", "audio", "envelope", "waveform", "band-audio")
        outputs = (*stable, "features", "events")
        args = (*CROP, "--hop", 49, "--event-db", -22, "--event-gap", 1, "--event-min", 2)
        native = self.export(outputs, "--fft", M, *args)
        padded = self.export(outputs, *PADDED, *args)
        for name in stable:
            self.assertEqual(native[name], padded[name], name)
        self.assertEqual(padded["audio"], padded["band-audio"])
        self.assertTrue(any(row["pitch_hz"] for row in rows(padded["pitch"])))
        starts = list(range(START, STOP - M + 1, 49))
        for name in ("features", "pitch", "stereo"):
            found = rows(padded[name])
            self.assertEqual([int(r["start_sample"]) for r in found], starts)
            self.assertEqual([float(r["time_s"]) for r in found], [(s + M//2) / RATE for s in starts])
        for left, right in zip(rows(native["features"]), rows(padded["features"])):
            for key in ("frame", "start_sample", "time_s", "valid_samples", "rms", "peak"):
                self.assertEqual(left[key], right[key], key)
            self.assertEqual(int(right["valid_samples"]), M)
            self.assertAlmostEqual(float(left["band_power"]), float(right["band_power"]), delta=1e-12)
        a, b = rows(native["events"]), rows(padded["events"])
        self.assertEqual((len(a), len(b)), (2, 2))
        for left, right in zip(a, b):
            for key in ("event_id", "first_frame", "last_frame", "active_frames", "start_sample",
                        "end_sample_exclusive", "start_s", "end_s", "duration_s"):
                self.assertEqual(left[key], right[key], key)
            self.assertAlmostEqual(float(left["mean_band_power"]), float(right["mean_band_power"]),
                                   delta=1e-12)

    def test_short_selection_padding_and_unpadded_timeline(self):
        settings = (*PADDED, "--start-sample", 377, "--end-sample", 490, "--channel", 1)
        plan = self.plan(*settings)
        stft = plan["stft"]
        self.assertEqual(stft["frames"], 1)
        self.assertEqual(stft["padded_samples"], 143)
        self.assertEqual(stft["zero_padding_per_frame"], 768)
        self.assertEqual(stft["ignored_tail_samples"], 0)
        outputs = ("features", "pitch", "stereo", "peaks", "events", "audio")
        result = self.export(outputs, *settings, "--refine", "--top", 1, "--event-db", -60)
        for name in ("features", "pitch", "stereo", "peaks"):
            row, = rows(result[name])
            self.assertEqual(int(row["start_sample"]), 377)
            self.assertEqual(float(row["time_s"]), (377 + M//2) / RATE)
            if name in ("features", "stereo"):
                self.assertEqual(int(row["valid_samples"]), 113)
        self.assertEqual(rows(result["pitch"])[0]["pitch_hz"], "")
        self.assertEqual(rows(result["peaks"])[0]["estimated_hz"], "")
        event, = rows(result["events"])
        self.assertEqual((event["start_sample"], event["end_sample_exclusive"]), ("377", "490"))
        with wave.open(io.BytesIO(result["audio"]), "rb") as clip:
            self.assertEqual(clip.getnframes(), 113)

    def test_chart_metadata_and_tables_use_the_padded_bin_grid(self):
        settings = (*CROP, *PADDED, "--min-hz", 997, "--max-hz", 1089)
        plan = self.plan(*settings)
        self.assertEqual(plan["stft"]["frames"], 38)
        self.assertEqual(plan["stft"]["bins"], 6)
        self.assertEqual(plan["selection"]["first_bin"], 63)
        self.assertEqual(plan["selection"]["last_bin"], 68)
        result = self.export(("png", "plot", "spectrum", "psd", "coherence"), *settings)
        self.assertIn(b"window 256", result["png"])
        self.assertIn(b"FFT 1024", result["png"])
        self.assertEqual(struct.unpack_from(">II", result["png"], 16), (38, 6))
        svg = ET.fromstring(result["plot"])
        caption = " ".join(svg.itertext())
        self.assertIn("Window 256", caption)
        self.assertIn("FFT 1024", caption)
        image = svg.find(".//{*}image")
        href = image.attrib["{http://www.w3.org/1999/xlink}href"]
        self.assertEqual(base64.b64decode(href.split(",", 1)[1], validate=True), result["png"])
        for name in ("psd", "coherence"):
            table = rows(result[name])
            self.assertEqual([int(r["bin"]) for r in table], list(range(63, 69)))
            self.assertEqual([float(r["frequency_hz"]) for r in table], [i * 16 for i in range(63, 69)])
            self.assertEqual({int(r["frames"]) for r in table}, {38})
        spectrum = rows(result["spectrum"])
        self.assertEqual(len(spectrum), 38 * 6)
        self.assertEqual(float(spectrum[-1]["time_s"]), plan["stft"]["last_center_s"])

    def test_refine_uses_real_window_length_for_an_isolated_off_bin_tone(self):
        frequency = 2005.25
        tone = (round(16384 * math.cos(math.tau * frequency * i / RATE + .35)) for i in range(3*M))
        self.write(b"".join(struct.pack("<h", s) for s in tone), 1)
        result = self.export(("peaks",), *PADDED, "--hop", M, "--refine", "--top", 1)
        peaks = rows(result["peaks"])
        self.assertEqual(len(peaks), 3)
        for index, row in enumerate(peaks):
            self.assertEqual(int(row["bin"]), 125)
            self.assertEqual(float(row["frequency_hz"]), 2000)
            self.assertEqual(float(row["time_s"]), (index*M + M//2) / RATE)
            self.assertTrue(row["estimated_hz"])
            self.assertAlmostEqual(float(row["estimated_hz"]), frequency, delta=.25)
            self.assertAlmostEqual(float(row["estimated_amplitude"]), .5, delta=.002)

    def test_argument_limits_and_invalid_combinations_preserve_existing_files(self):
        prior = self.root / "results.csv"
        prior.write_bytes(b"prior analysis")
        for flags in (("--window",), ("--window", ""), ("--window", 0), ("--window", 8),
                      ("--window", 193), ("--window", -16), ("--window", "64.0"),
                      ("--window", 131072), ("--window", 64, "--window", 64),
                      ("--window", 512, "--fft", 256), ("--fft", 64, "--window", 128),
                      (*PADDED, "--hop", M + 1)):
            with self.subTest(options=flags):
                self.invoke("--inspect", *flags, code=2)
                self.invoke("--features", prior, "--force", "--quiet", *flags, code=2)
        self.invoke(*PADDED, "--hop", M, "--pitch", "pitch.csv", "--pitch-low", 128, "--quiet")
        self.invoke(*PADDED, "--pitch", prior, "--pitch-low", 64, "--force", code=2)
        self.invoke(*PADDED, "--hop", M//2, "--band-audio", "band.wav", "--quiet")
        self.invoke(*PADDED, "--hop", M//2 + 1, "--band-audio", "band.wav",
                    "--features", prior, "--force", code=2)
        self.invoke(*PADDED, "--psd", prior, "--coherence", "./results.csv", "--force", code=1)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
