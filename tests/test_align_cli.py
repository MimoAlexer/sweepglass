"""CLI integration for planning and saving an aligned WAV pair."""

import csv
import errno
import json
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
RATE, START, END = 16000, 31, 796
CROP = ("--start-sample", START, "--end-sample", END)
GRID = ("--window", 128, "--fft", 512, "--hop", 43)
LAST_RIFF = ((1 << 32) - 1 - 36) // 8
MAX_RATE = ((1 << 32) - 1) // 8
PEERS = ("png", "plot", "peaks", "tracks", "features", "spectrum", "psd", "pitch",
         "events", "labels", "stereo", "coherence", "channel-stats", "audio",
         "band-audio", "waveform", "envelope", "delay")


def write_pcm(path, data, channels=2, rate=RATE, width=2):
    with wave.open(str(path), "wb") as stream:
        stream.setnchannels(channels)
        stream.setsampwidth(width)
        stream.setframerate(rate)
        stream.writeframes(data)


class AlignCliTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="sweepglass align ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / "delayed pair.wav"
        self.target = self.root / "aligned pair.wav"
        rng = random.Random(31687)
        left = [rng.randint(-29000, 29000) for _ in range(960)]
        right = [0] * 5 + [-x for x in left[:-5]]
        write_pcm(self.source, b"".join(struct.pack("<hh", *p) for p in zip(left, right)))

    def snapshot(self):
        result = {}
        for path in self.root.iterdir():
            state = path.lstat()
            data = (os.readlink(path) if path.is_symlink()
                    else path.read_bytes() if state.st_size <= 1048576 else None)
            result[path.name] = state.st_ino, state.st_size, state.st_mtime_ns, data
        return result

    def invoke(self, *args, source=None, code=0):
        before = self.snapshot() if code or "--inspect" in args else None
        command = [BINARY, source or self.source, *args]
        p = subprocess.run(list(map(str, command)), cwd=self.root, capture_output=True,
                           text=True, timeout=12)
        self.assertEqual(p.returncode, code, f"{command!r}\n{p.stderr}")
        if before is not None:
            self.assertEqual(self.snapshot(), before)
        if code or "--quiet" in args:
            self.assertEqual(p.stdout, "")
        if code:
            self.assertIn("sweepglass:", p.stderr)
            self.assertNotIn(".sweepglass-", p.stderr)
            return p.stderr
        self.assertEqual(p.stderr, "")
        return p.stdout

    def check_plan(self, start, stop, *args, lag=0, invert=False, fits=True):
        plan = json.loads(self.invoke("--inspect", *args))
        self.assertEqual(plan["selection"]["samples"], stop - start)
        self.assertEqual(plan["audio"]["samples"], stop - start)
        info = plan["aligned_audio"]
        self.assertIs(info["fits_limits"], fits)
        self.assertIs(info["invert_right"], invert)
        count = stop - start - abs(lag)
        expected = dict(channels=2, bits_per_sample=32, samples=count, lag_samples=lag,
                        left_start_sample=start + max(0, -lag),
                        right_start_sample=start + max(0, lag))
        if fits:
            small = count <= LAST_RIFF
            expected.update(container="RIFF" if small else "RF64", data_bytes=8 * count,
                            file_bytes=8 * count + (44 if small else 80))
        else:
            expected.update(container=None, data_bytes=None, file_bytes=None)
        self.assertEqual({key: info[key] for key in expected}, expected)
        return plan

    def check_wav(self, count, rate=RATE):
        self.assertEqual(self.target.stat().st_size, 44 + 8 * count)
        with wave.open(str(self.target), "rb") as stream:
            self.assertEqual((stream.getnchannels(), stream.getsampwidth(), stream.getframerate(),
                              stream.getnframes(), stream.getcomptype()), (2, 4, rate, count, "NONE"))
            self.assertEqual(len(stream.readframes(count + 1)), count * 8)
        info = json.loads(self.invoke("--inspect", source=self.target))["input"]
        self.assertEqual((info["channels"], info["bits_per_sample"], info["sample_rate_hz"],
                          info["samples_per_channel"]), (2, 32, rate, count))

    def test_standalone_and_inspection_preserve_the_original_analysis_grid(self):
        help_text = subprocess.check_output([BINARY, "--help"], text=True, timeout=10)
        for flag in ("--aligned-audio", "--lag-samples", "--invert-right"):
            self.assertIn(flag, help_text)
        args = (*CROP, *GRID, "--channel", 1)
        base = self.check_plan(START, END, *args)
        self.assertGreater(base["stft"]["ignored_tail_samples"], 0)
        summary = self.invoke(*args, "--aligned-audio", self.target)
        self.assertIn(self.target.name, summary)
        self.check_wav(END - START)
        for lag, invert in (("+5", True), ("-7", False), (None, True), ("+0", False)):
            with self.subTest(lag=lag, invert=invert):
                flags = () if lag is None else ("--lag-samples", lag)
                if invert:
                    flags += ("--invert-right",)
                shift = int(lag or 0)
                plan = self.check_plan(START, END, *args, *flags, lag=shift, invert=invert)
                for key in ("selection", "stft", "csv", "audio"):
                    self.assertEqual(base[key], plan[key], key)
                self.invoke(*flags, *args, "--aligned-audio", self.target, "--force", "--quiet")
                self.check_wav(END - START - abs(shift))

    def test_extreme_signed_lags_can_leave_exactly_one_frame(self):
        write_pcm(self.source, struct.pack("<hh", 111, -222) * 32810)
        for lag in ("+32768", "-32768"):
            with self.subTest(lag=lag):
                args = ("--lag-samples", lag, "--start-sample", 9, "--fft", 16)
                valid = (*args, "--end-sample", 32778)
                self.check_plan(9, 32778, *valid, lag=int(lag))
                self.invoke(*valid, "--aligned-audio", self.target, "--force", "--quiet")
                self.check_wav(1)
                for end in (32777, 32776):
                    self.invoke("--inspect", *args, "--end-sample", end, code=2)
                    self.invoke(*args, "--end-sample", end, "--aligned-audio", self.target,
                                "--features", "new.csv", "--quiet", "--force", code=2)

    def test_delayed_inverted_input_round_trips_through_delay_measurement(self):
        table = self.root / "measured.csv"

        def measure(source, *args):
            self.invoke(*args, *GRID, "--delay", table, "--max-lag", 9, "--quiet",
                        "--force", source=source)
            with table.open(encoding="ascii", newline="") as stream:
                rows = list(csv.DictReader(stream))
            self.assertTrue(rows)
            return rows

        before = measure(self.source, *CROP)
        self.assertEqual({int(row["lag_samples"]) for row in before}, {5})
        self.assertTrue(all(float(row["correlation"]) < 0 for row in before))
        self.invoke(*CROP, "--aligned-audio", self.target, "--invert-right",
                    "--lag-samples", before[0]["lag_samples"], "--quiet")
        after = measure(self.target)
        self.assertEqual({int(row["lag_samples"]) for row in after}, {0})
        for row in after:
            self.assertAlmostEqual(float(row["correlation"]), 1, delta=1e-10)

    def test_combined_export_leaves_all_other_outputs_unchanged(self):
        aligned = ("--aligned-audio", self.target, "--lag-samples", "+5", "--invert-right")
        self.invoke(*CROP, *aligned, "--quiet")
        expected = self.target.read_bytes()
        self.target.unlink()
        paths = {name: self.root / ("peer." + name) for name in PEERS}
        outputs = [item for name, path in paths.items() for item in ("--" + name, path)]
        grouped = (*CROP, *GRID, *outputs, "--quiet", "--channel", "side", "--max-lag", 9,
                   "--min-hz", 250, "--max-hz", 3000, "--top", 3, "--refine", "--phase",
                   "--overlay-tracks", 2, "--event-db", -40, "--mark-events", "--band-gain-db", -6,
                   "--log-frequency", "--max-width", 7, "--max-height", 12, "--columns", 19)
        self.invoke(*grouped)
        baseline = {name: path.read_bytes() for name, path in paths.items()}
        for path in paths.values():
            path.unlink()
        self.invoke(*grouped, *aligned)
        self.assertEqual(self.target.read_bytes(), expected)
        for name, path in paths.items():
            self.assertEqual(path.read_bytes(), baseline[name], name)
        self.assertEqual(set(self.root.iterdir()), {self.source, self.target, *paths.values()})

    def test_modifiers_require_stereo_even_for_inspection(self):
        self.target.write_bytes(b"old result")
        for channels in (1, 3, 8):
            with self.subTest(channels=channels):
                write_pcm(self.source, bytes(128 * channels * 2), channels=channels)
                args = ("--channel", channels)
                self.assertIsNone(json.loads(self.invoke("--inspect", *args))["aligned_audio"])
                for flags in (("--lag-samples", 0), ("--invert-right",)):
                    self.invoke("--inspect", *args, *flags, code=2)
                self.invoke(*args, "--aligned-audio", self.target, "--audio", "other.wav",
                            "--force", "--quiet", code=2)

    def test_usage_errors_and_integer_boundaries(self):
        # Length alone would allow 32769, so this checks the independent parser limit.
        write_pcm(self.source, bytes(33000 * 4))
        self.target.write_bytes(b"old result")
        for flags in (("--aligned-audio",), ("--aligned-audio", ""), ("--aligned-audio", "--quiet"),
                      ("--aligned-audio", "a", "--aligned-audio", "b"),
                      ("--aligned-audio", "a", "--inspect"), ("--audio", "a", "--invert-right"),
                      ("--delay", "a", "--lag-samples", 0), ("--aligned-audio", "a", "--max-lag", 2),
                      ("--aligned-audio", "a", "--lag-samples"),
                      ("--inspect", "--lag-samples", 1, "--lag-samples", 2),
                      ("--aligned-audio", "a", "--invert-right", "--invert-right")):
            with self.subTest(options=flags):
                self.invoke(*flags, code=2)
        for value in ("+", "-", "++1", "+-1", "1.5", "2e2", "-32769", "+32769", 1 << 64):
            with self.subTest(invalid_lag=value):
                self.invoke("--aligned-audio", self.target, "--lag-samples", value, "--quiet",
                            "--force", "--delay", "new.csv", code=2)

    def test_preflight_rejects_collisions_before_writing_any_output(self):
        self.target.write_bytes(b"old result")
        error = self.invoke("--aligned-audio", self.target, "--delay", "new.csv", "--quiet", code=1)
        self.assertIn(self.target.name, error)
        self.invoke("--aligned-audio", self.source, "--audio", "new.wav", "--force", code=1)
        self.invoke("--aligned-audio", "missing/new.wav", "--psd", self.target, "--force", code=1)
        for name in PEERS:
            with self.subTest(peer=name):
                self.invoke("--force", "--aligned-audio", "same", "--" + name, "./same", code=1)
        alias = self.root / "alias.wav"
        try:
            os.link(self.source, alias)
        except (OSError, NotImplementedError) as error:
            self.skipTest(f"hard links unavailable: {error}")
        self.invoke("--force", "--aligned-audio", alias, "--delay", self.target, code=1)

    def test_byte_rate_limit_is_specific_to_stereo_pcm32(self):
        write_pcm(self.source, bytes(range(128)), rate=MAX_RATE, width=1)
        self.check_plan(0, 64)
        self.invoke("--aligned-audio", self.target, "--quiet")
        self.check_wav(64, MAX_RATE)
        write_pcm(self.source, bytes(range(128)), rate=MAX_RATE + 1, width=1)
        plan = self.check_plan(0, 64, "--lag-samples", -3, lag=-3, fits=False)
        self.assertIs(plan["audio"]["fits_limits"], True)
        self.invoke("--audio", "mono.wav", "--quiet")
        self.invoke("--aligned-audio", self.target, "--audio", "mono.wav", "--force", code=2)

    def test_one_sample_of_lag_can_change_rf64_to_riff(self):
        # A sparse stereo PCM8 input is only inspected. The stereo PCM32
        # output crosses the RIFF size boundary one sample before trimming.
        count = LAST_RIFF + 1
        size = count * 2
        prefix = struct.pack("<4sI4s4sIHHIIHH4sI", b"RIFF", 36 + size, b"WAVE", b"fmt ",
                             16, 1, 2, RATE, RATE * 2, 2, 8, b"data", size)
        with self.source.open("w+b", buffering=0) as stream:
            stream.seek(1 << 20)
            stream.write(b"\0")
            blocks = getattr(os.fstat(stream.fileno()), "st_blocks", None)
            if blocks is None or blocks * 512 >= 1 << 18:
                self.skipTest("sparse file support unavailable")
            stream.seek(0)
            stream.truncate(0)
            stream.write(prefix)
            try:
                stream.seek(len(prefix) + size - 1)
                stream.write(b"\0")
            except OSError as error:
                if error.errno in (errno.EFBIG, errno.ENOSPC, errno.EINVAL, errno.EOVERFLOW):
                    self.skipTest("filesystem cannot represent the sparse input")
                raise
            self.assertLess(os.fstat(stream.fileno()).st_blocks * 512, 1 << 20)
        plan = self.check_plan(0, count)
        self.assertEqual(plan["audio"]["container"], "RIFF")
        for lag in (-1, 1):
            self.check_plan(0, count, "--lag-samples", lag, lag=lag)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
