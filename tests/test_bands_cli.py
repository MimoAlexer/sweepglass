"""Fractional-octave CSV planning, crops and interoperability at the CLI."""

import csv
import json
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
HEADER = ("band_index,center_hz,lower_hz,upper_hz,first_bin,last_bin,bins,frames,"
          "mean_power,rms,rms_dbfs,max_power,max_frame,max_time_s")
RATE, FFT, WINDOW, HOP = 16000, 256, 128, 43
START, END = 31, 796
CROP = ("--start-sample", START, "--end-sample", END)
GRID = ("--fft", FFT, "--window", WINDOW, "--hop", HOP)
PEERS = ("png", "plot", "peaks", "tracks", "features", "spectrum", "psd", "pitch",
         "events", "labels", "stereo", "coherence", "channel-stats", "audio",
         "band-audio", "waveform", "envelope", "delay", "aligned-audio")


def groups(first, last, divisions):
    # A DC row precedes the positive occupied indices. At high resolution
    # many theoretical bands have no bin center and must be left out.
    occupied = {}
    for k in range(first, last + 1):
        hz = k * RATE / FFT
        index = math.floor(divisions * math.log2(hz / 1000) + 0.5) if k else None
        occupied.setdefault(index, []).append(k)
    return list(occupied.items())


class BandsCliTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="sweepglass bands ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "field recording.wav"
        self.target = self.root / "band levels.csv"
        rng = random.Random(672)
        # A silent right channel tests zero-power rows without roundoff.
        data = b"".join(struct.pack("<hh", rng.randint(-19000, 20000), 0) for _ in range(960))
        with wave.open(str(self.source), "wb") as stream:
            stream.setnchannels(2)
            stream.setsampwidth(2)
            stream.setframerate(RATE)
            stream.writeframes(data)

    def snapshot(self):
        return {p.name: (p.stat().st_ino, p.stat().st_mtime_ns, p.read_bytes())
                for p in self.root.iterdir()}

    def invoke(self, *args, code=0):
        before = self.snapshot() if code or "--inspect" in args else None
        command = [BINARY, self.source, *GRID, *args]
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
        with self.target.open(newline="", encoding="ascii") as stream:
            reader = csv.DictReader(stream)
            self.assertEqual(reader.fieldnames, HEADER.split(","))
            rows = list(reader)
        self.assertTrue(rows)
        self.assertTrue(all(None not in row and None not in row.values() for row in rows))
        return rows

    def check_groups(self, first, last, divisions, *args, count=END - START):
        expected = groups(first, last, divisions)
        frames = 1 + max(0, count - WINDOW) // HOP
        plan = json.loads(self.invoke("--inspect", *args))
        self.assertEqual(plan["csv"]["band_rows"], len(expected))
        self.assertEqual(plan["csv"]["psd_rows"], last - first + 1)
        self.assertEqual(plan["stft"]["frames"], frames)
        self.invoke("--bands", self.target, *args, "--force", "--quiet")
        rows = self.rows()
        self.assertEqual(len(rows), len(expected))
        for row, (index, bins) in zip(rows, expected):
            self.assertEqual([int(row[k]) for k in ("first_bin", "last_bin", "bins", "frames")],
                             [bins[0], bins[-1], len(bins), frames])
            if index is None:
                self.assertEqual([row[k] for k in ("band_index", "lower_hz", "upper_hz")], [""] * 3)
                self.assertEqual(float(row["center_hz"]), 0)
            else:
                self.assertEqual(int(row["band_index"]), index)
                for key, offset in (("lower_hz", -0.5), ("center_hz", 0), ("upper_hz", 0.5)):
                    hz = 1000 * 2 ** ((index + offset) / divisions)
                    self.assertAlmostEqual(float(row[key]), hz, delta=hz * 1e-11)
            peak = int(row["max_frame"])
            self.assertIn(peak, range(frames))
            time = (START + peak * HOP + WINDOW / 2) / RATE
            self.assertAlmostEqual(float(row["max_time_s"]), time, delta=1e-12)
        return rows

    def test_default_thirds_match_explicit_setting(self):
        help_text = subprocess.check_output([BINARY, "--help"], text=True, timeout=10)
        self.assertIn("--bands FILE", help_text)
        self.assertIn("--bands-per-octave", help_text)
        summary = self.invoke(*CROP, "--bands", self.target)
        self.assertIn(self.target.name, summary)
        self.assertEqual(set(self.root.iterdir()), {self.source, self.target})
        default = self.target.read_bytes()
        plan = json.loads(self.invoke(*CROP, "--inspect"))
        self.assertEqual(plan["csv"]["band_rows"], len(groups(0, FFT // 2, 3)))
        for divisions in (1, 3, 6, 12, 24):
            with self.subTest(divisions=divisions):
                self.check_groups(0, FFT // 2, divisions, *CROP, "--bands-per-octave", divisions)
                if divisions == 3:
                    self.assertEqual(self.target.read_bytes(), default)

    def test_occupied_bands_retain_nominal_edges_after_cropping(self):
        for low, high, first, last, divisions in (
            (0, 0, 0, 0, 6), (0, 126, 0, 2, 24), (62.5, 62.5, 1, 1, 3),
            (616, 1212, 10, 19, 1), (751, 1187, 13, 18, 3),
            (1000, 1000, 16, 16, 24), (7999, 8000, 128, 128, 12),
        ):
            with self.subTest(low=low, high=high, divisions=divisions):
                self.check_groups(first, last, divisions, *CROP, "--min-hz", low,
                                  "--max-hz", high, "--bands-per-octave", divisions)

    def test_silent_ties_use_first_frame_including_right_padding(self):
        for count in (END - START, 19):
            with self.subTest(count=count):
                rows = self.check_groups(0, 128, 3, "--start-sample", START, "--channel", 2,
                                         "--end-sample", START + count, count=count)
                for row in rows:
                    self.assertEqual(row["rms_dbfs"], "-inf")
                    self.assertEqual(int(row["max_frame"]), 0)
                    for key in ("mean_power", "max_power", "rms"):
                        self.assertEqual(float(row[key]), 0)

    def test_combined_exports_match_standalone_and_psd_bin_totals(self):
        # Image pooling and the log axis must not omit DC from the table.
        common = (*CROP, "--pair", "2,1", "--channel", "side", "--max-hz", 4827, "--quiet")
        flags = ("--bands", self.target, "--bands-per-octave", 6)
        self.invoke(*common, *flags)
        expected = self.target.read_bytes()
        self.target.unlink()
        paths = {name: self.root / ("peer." + name) for name in PEERS}
        outputs = [item for name, path in paths.items() for item in ("--" + name, path)]
        grouped = (*common, *outputs, "--max-lag", 9, "--lag-samples", -3, "--invert-right",
                   "--top", 3, "--phase", "--refine", "--overlay-tracks", 2, "--event-db", -40,
                   "--mark-events", "--band-gain-db", -6, "--log-frequency",
                   "--max-width", 7, "--max-height", 12, "--columns", 19)
        self.invoke(*grouped)
        baseline = {name: path.read_bytes() for name, path in paths.items()}
        for path in paths.values():
            path.unlink()
        self.invoke(*flags, *grouped)
        self.assertEqual(self.target.read_bytes(), expected)
        for name, path in paths.items():
            self.assertEqual(path.read_bytes(), baseline[name], name)
        self.assertEqual(set(self.root.iterdir()), {self.source, self.target, *paths.values()})
        with paths["psd"].open(newline="", encoding="ascii") as stream:
            psd = {int(r["bin"]): float(r["mean_power"]) for r in csv.DictReader(stream)}
        rows = self.rows()
        self.assertEqual(rows[0]["band_index"], "")
        self.assertEqual(int(rows[-1]["last_bin"]), 77)
        for row in rows:
            first, last = int(row["first_bin"]), int(row["last_bin"])
            mean = math.fsum(psd[k] for k in range(first, last + 1))
            self.assertGreater(mean, 0)
            self.assertAlmostEqual(float(row["mean_power"]), mean, delta=mean * 1e-10)
            self.assertAlmostEqual(float(row["rms"]), math.sqrt(mean), delta=1e-12)
            self.assertAlmostEqual(float(row["rms_dbfs"]), 10 * math.log10(mean), delta=1e-9)
            self.assertGreaterEqual(float(row["max_power"]), float(row["mean_power"]))

    def test_invalid_divisions_and_unrelated_controls_do_not_write(self):
        self.target.write_bytes(b"prior table")
        for args in (("--bands",), ("--bands", ""), ("--bands", "--quiet"),
                     ("--bands", "a", "--bands", "b"), ("--inspect", "--bands", "a"),
                     ("--bands", "a", "--bands-per-octave"),
                     ("--inspect", "--bands-per-octave", 1, "--bands-per-octave", 6),
                     ("--psd", "a", "--bands-per-octave", 3),
                     ("--band-audio", "a", "--bands-per-octave", 1),
                     ("--bands", "a", "--band-gain-db", -3),
                     ("--bands", "a", "--log-frequency"), ("--bands", "a", "--phase"),
                     ("--bands", "a", "--pair", "1,2"), ("--bands", "a", "--event-db", -40)):
            with self.subTest(options=args):
                self.invoke(*args, code=2)
        for value in (-1, 0, 2, 4, 5, 7, 8, 9, 18, 23, 25, 48, "3.0", "6e0", 1 << 64):
            with self.subTest(divisions=value):
                self.invoke("--inspect", "--bands-per-octave", value, code=2)
                self.invoke("--bands", self.target, "--bands-per-octave", value,
                            "--force", "--quiet", "--psd", "new.csv", code=2)

    def test_destination_protection_covers_existing_and_alias_paths(self):
        self.target.write_bytes(b"prior table")
        error = self.invoke("--bands", self.target, "--png", "new.png", "--quiet", code=1)
        self.assertIn(self.target.name, error)
        self.invoke("--bands", self.source, "--force", "--audio", "new.wav", code=1)
        self.invoke("--bands", "missing/levels.csv", "--psd", self.target, "--force", code=1)
        for name in PEERS:
            with self.subTest(output=name):
                self.invoke("--force", "--bands", "same", "--" + name, "./same", code=1)
        original = self.source.read_bytes()
        self.invoke("--bands", self.target, "--force", "--quiet")
        self.assertTrue(self.rows())
        self.assertEqual(self.source.read_bytes(), original)
        alias = self.root / "alias.csv"
        try:
            os.link(self.target, alias)
        except (OSError, NotImplementedError) as error:
            self.skipTest(f"hard links unavailable: {error}")
        self.invoke("--force", "--bands", self.target, "--psd", alias, code=1)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
