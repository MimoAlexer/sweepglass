"""End-to-end delay table planning, channel routing and export safety."""

import csv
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
HEADER = ("frame,start_sample,time_s,valid_samples,max_lag,lag_samples,lag_ms,"
          "correlation,runner_up_abs")
RATE, WINDOW, HOP, SHIFT = 16000, 128, 43, 5
START, STOP = 31, 796
CROP = ("--start-sample", START, "--end-sample", STOP)
GRID = (*CROP, "--window", WINDOW, "--hop", HOP)
PEERS = ("png", "plot", "peaks", "tracks", "features", "spectrum", "psd", "pitch",
         "events", "labels", "stereo", "coherence", "channel-stats", "audio",
         "band-audio", "waveform", "envelope")


def shifted_pair(reverse=False):
    # The second stored channel repeats the first five samples later. A
    # nonstandard FC/SL speaker mask makes channel routing observable too.
    rng = random.Random(31687)
    left = [rng.randint(-300000, 300000) for _ in range(960)]
    right = [0] * SHIFT + left[:-SHIFT]
    if reverse:
        left, right = right, left
    fmt = struct.pack("<HHIIHHHHI", 0xfffe, 2, RATE, RATE * 6, 6, 24, 22, 20, 0x204)
    fmt += bytes.fromhex("01000000 0000 1000 8000 00aa00389b71")
    data = b"".join((v << 4).to_bytes(3, "little", signed=True)
                    for pair in zip(left, right) for v in pair)
    body = b"WAVEfmt " + struct.pack("<I", len(fmt)) + fmt
    body += b"data" + struct.pack("<I", len(data)) + data
    return b"RIFF" + struct.pack("<I", len(body)) + body


class DelayCliTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="sweepglass delay ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "microphone pair.wav"
        self.source.write_bytes(shifted_pair())
        self.table = self.root / "arrival times.csv"

    def snapshot(self):
        return {p.name: (p.lstat().st_ino, p.lstat().st_mode,
                         os.readlink(p) if p.is_symlink() else p.read_bytes())
                for p in self.root.iterdir()}

    def invoke(self, *args, code=0):
        before = self.snapshot() if code or "--inspect" in args else None
        command = [BINARY, self.source, *args]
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

    def rows(self):
        with self.table.open(newline="", encoding="ascii") as stream:
            reader = csv.DictReader(stream)
            self.assertEqual(reader.fieldnames, HEADER.split(","))
            rows = list(reader)
        self.assertTrue(rows)
        self.assertTrue(all(None not in row and None not in row.values() for row in rows))
        return rows

    def test_standalone_and_inspection_use_the_same_window_grid(self):
        help_text = subprocess.check_output([BINARY, "--help"], text=True, timeout=10)
        self.assertIn("--delay", help_text)
        self.assertIn("--max-lag", help_text)
        args = (*GRID, "--fft", 512)
        plan = json.loads(self.invoke("--inspect", *args))
        starts = list(range(START, STOP - WINDOW + 1, HOP))
        self.assertEqual(plan["csv"]["delay_rows"], len(starts))
        self.assertEqual(plan["stft"]["frames"], len(starts))
        summary = self.invoke(*args, "--delay", self.table)
        self.assertIn(self.table.name, summary)
        self.assertEqual(set(self.root.iterdir()), {self.source, self.table})
        rows = self.rows()
        self.assertEqual(len(rows), len(starts))
        for frame, (row, start) in enumerate(zip(rows, starts)):
            self.assertEqual([int(row[k]) for k in ("frame", "start_sample", "valid_samples", "max_lag")],
                             [frame, start, WINDOW, 64])
            self.assertAlmostEqual(float(row["time_s"]), (start + WINDOW / 2) / RATE, delta=1e-12)
            self.assertEqual(float(row["lag_samples"]), SHIFT)
            self.assertAlmostEqual(float(row["lag_ms"]), 1000 * SHIFT / RATE)
        self.source.write_bytes(shifted_pair(reverse=True))
        self.invoke(*args, "--delay", self.table, "--max-lag", SHIFT, "--force", "--quiet")
        self.assertEqual([float(r["lag_samples"]) for r in self.rows()], [-SHIFT] * len(starts))

    def test_default_limit_explicit_bounds_and_clipping_to_valid_samples(self):
        # Requested lag is validated against the real window, then reduced
        # for a short input. The zero-padded FFT size does not enter the limit.
        for window, count, requested, effective in (
            (16, 16, None, 8), (64, 64, None, 32), (256, 256, None, 64),
            (256, 256, 128, 128), (128, 128, 1, 1), (128, 19, None, 9),
            (128, 19, 7, 7), (128, 19, 64, 9), (128, 1, 64, 0),
            (65536, 93, 32768, 46),
        ):
            with self.subTest(window=window, samples=count, requested=requested):
                args = ("--window", window, "--fft", max(512, window), "--start-sample", START,
                        "--end-sample", START + count)
                plan = json.loads(self.invoke("--inspect", *args))
                self.assertEqual(plan["csv"]["delay_rows"], 1)
                flags = () if requested is None else ("--max-lag", requested)
                self.invoke(*args, *flags, "--delay", self.table, "--quiet", "--force")
                row, = self.rows()
                self.assertEqual(int(row["start_sample"]), START)
                self.assertEqual(int(row["valid_samples"]), count)
                self.assertEqual(int(row["max_lag"]), effective)
                self.assertAlmostEqual(float(row["time_s"]), (START + window / 2) / RATE, delta=1e-12)

    def test_uses_stored_pair_despite_channel_or_spectral_selection(self):
        args = (*GRID, "--max-lag", 9, "--delay", self.table, "--quiet")
        self.invoke(*args, "--fft", WINDOW)
        baseline = self.table.read_bytes()
        for channel in (1, 2, "FC", "sl", "mid", "side", "mix"):
            with self.subTest(channel=channel):
                self.table.unlink()
                self.invoke(*args, "--fft", 512, "--channel", channel, "--min-hz", 500,
                            "--max-hz", 500, "--top", 1, "--floor-db", -1)
                self.assertEqual(self.table.read_bytes(), baseline)
        for channel in (3, "FL"):
            self.invoke(*args, "--channel", channel, "--force", code=2)

    def test_non_stereo_plans_are_null_even_for_a_numbered_channel(self):
        self.table.write_bytes(b"prior table")
        for channels in (1, 3, 8):
            with self.subTest(channels=channels):
                with wave.open(str(self.source), "wb") as stream:
                    stream.setnchannels(channels)
                    stream.setsampwidth(2)
                    stream.setframerate(RATE)
                    stream.writeframes(bytes(512 * channels * 2))
                for mode in ("mix", channels):
                    args = ("--channel", mode, "--fft", 128)
                    plan = json.loads(self.invoke("--inspect", *args))
                    self.assertIsNone(plan["csv"]["delay_rows"])
                    self.invoke(*args, "--delay", self.table, "--features", "new.csv",
                                "--quiet", "--force", code=2)

    def test_combined_run_preserves_every_existing_export(self):
        common = (*GRID, "--fft", 512, "--quiet")
        delay = ("--delay", self.table, "--max-lag", 13)
        self.invoke(*common, *delay)
        expected_delay = self.table.read_bytes()
        self.table.unlink()
        paths = {name: self.root / ("peer." + name) for name in PEERS}
        outputs = [item for name, path in paths.items() for item in ("--" + name, path)]
        grouped = (*common, *outputs, "--channel", "side", "--min-hz", 250, "--max-hz", 3000,
                   "--top", 3, "--refine", "--phase", "--overlay-tracks", 2,
                   "--event-db", -40, "--mark-events", "--band-gain-db", -6,
                   "--log-frequency", "--max-width", 7, "--max-height", 12, "--columns", 19)
        self.invoke(*grouped)
        baseline = {name: path.read_bytes() for name, path in paths.items()}
        for path in paths.values():
            path.unlink()
        self.invoke(*grouped, *delay)
        self.assertEqual(self.table.read_bytes(), expected_delay)
        for name, path in paths.items():
            self.assertEqual(path.read_bytes(), baseline[name], name)
        self.assertEqual(set(self.root.iterdir()), {self.source, self.table, *paths.values()})

    def test_lag_is_an_integer_bounded_by_window_and_requires_delay(self):
        self.table.write_bytes(b"prior table")
        for flags in (("--delay",), ("--delay", ""), ("--delay", "--quiet"),
                      ("--delay", "first", "--delay", "second"),
                      ("--delay", "new", "--inspect"), ("--inspect", "--max-lag", 64),
                      ("--stereo", "other", "--max-lag", 5), ("--coherence", "other", "--max-lag", 8),
                      ("--delay", "new", "--max-lag"), ("--delay", "new", "--phase"),
                      ("--delay", "new", "--max-lag", 4, "--max-lag", 5)):
            with self.subTest(options=flags):
                self.invoke(*flags, code=2)
        for value in (0, -1, 65, 256, "3.5", "2e1", 1 << 64):
            with self.subTest(lag=value):
                self.invoke(*GRID, "--fft", 512, "--delay", self.table, "--max-lag", value,
                            "--force", "--quiet", "--peaks", "new.csv", code=2)

    def test_preflight_prevents_overwrites_and_aliases(self):
        self.table.write_bytes(b"prior delay")
        error = self.invoke("--delay", self.table, "--features", "new.csv", "--quiet", code=1)
        self.assertIn(self.table.name, error)
        self.invoke("--delay", self.source, "--stereo", "new.csv", "--force", code=1)
        self.invoke("--delay", "missing/new.csv", "--psd", self.table, "--force", code=1)
        for output in PEERS:
            with self.subTest(peer=output):
                self.invoke("--force", "--delay", "same", "--" + output, "./same", code=1)
        original = self.source.read_bytes()
        self.invoke("--delay", self.table, "--force", "--quiet")
        self.assertEqual(len(self.rows()), 1)
        self.assertEqual(self.source.read_bytes(), original)
        peer = self.root / "prior stereo.csv"
        try:
            os.link(self.table, peer)
        except (OSError, NotImplementedError) as error:
            self.skipTest(f"hard links unavailable: {error}")
        self.invoke("--delay", self.table, "--stereo", peer, "--force", code=1)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
