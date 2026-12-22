"""Opt-in phase CSV schemas and history through the real command line."""

import csv
import io
import math
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
import wave


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
BASE = "frame,start_sample,time_s,bin,frequency_hz,amplitude,dbfs".split(",")
FIT = ["estimated_hz", "estimated_amplitude", "estimated_dbfs"]
PHASE = ["phase_rad", "instant_hz"]
PEERS = ("png", "plot", "tracks", "events", "labels", "pitch", "features", "stereo",
         "channel-stats", "psd", "coherence", "waveform", "envelope", "audio", "band-audio")
RATE, START, HOP = 16384, 7, 43
GRID = ("--window", 128, "--fft", 256, "--hop", HOP, "--channel", 1,
        "--end-sample", 670, "--top", 2)
SETTINGS = (*GRID, "--start-sample", START)
TONES = {18: (1152, .28), 42: (2688, -.61)}


def key(row):
    return int(row["frame"]), int(row["bin"])


class PhaseCliTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="sweepglass phase ")
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.source = self.root / "reference.wav"
        # Both sinusoids have an odd number of periods in the Hann window.
        # A center-referenced phase would be displaced by pi for these tones.
        data = bytearray()
        for i in range(704):
            a, b = (math.cos(math.tau * hz * i / RATE + phase) for hz, phase in TONES.values())
            left = round((.5 * a + .125 * b) * (1 << 31))
            right = round(.25 * (1 << 31) * math.sin(math.tau * i / 8))
            data.extend(struct.pack("<ii", left, right))
        self.write(data, channels=2, width=4)

    def write(self, data, channels=1, width=2):
        with wave.open(str(self.source), "wb") as stream:
            stream.setnchannels(channels)
            stream.setsampwidth(width)
            stream.setframerate(RATE)
            stream.writeframes(data)

    def invoke(self, *args, code=0):
        cmd = [BINARY, self.source, *args]
        p = subprocess.run(list(map(str, cmd)), cwd=self.root, capture_output=True,
                           text=True, timeout=15)
        self.assertEqual(p.returncode, code, f"{cmd!r}\n{p.stderr}")
        self.assertEqual(p.stdout, "")
        self.assertEqual(bool(p.stderr), bool(code))
        if code:
            self.assertIn("sweepglass:", p.stderr)

    def export(self, formats, *args):
        with tempfile.TemporaryDirectory(dir=self.root) as temp:
            paths = {flag: Path(temp) / flag for flag in formats}
            flags = [item for name, path in paths.items() for item in ("--" + name, path)]
            self.invoke(*args, "--quiet", *flags)
            return {name: path.read_bytes() for name, path in paths.items()}

    def read(self, data, columns):
        reader = csv.DictReader(io.StringIO(data.decode("ascii")))
        self.assertEqual(reader.fieldnames, columns)
        rows = list(reader)
        self.assertTrue(rows)
        self.assertTrue(all(None not in row and None not in row.values() for row in rows))
        return rows

    def test_opt_in_schema_and_cross_table_agreement(self):
        self.assertIn("--phase", subprocess.check_output([BINARY, "--help"], text=True, timeout=10))
        for refine in (False, True):
            with self.subTest(refine=refine):
                args = (*SETTINGS, "--floor-db", -32) + (("--refine",) if refine else ())
                outputs = ("peaks", "spectrum")
                normal = self.export(outputs, *args)
                phased = self.export(outputs, *args, "--phase")
                prefix = BASE + ["rank"] + (FIT if refine else [])
                for name, columns in (("peaks", prefix), ("spectrum", BASE)):
                    old = self.read(normal[name], columns)
                    new = self.read(phased[name], columns + PHASE)
                    self.assertEqual([{k: row[k] for k in columns} for row in new], old)
                peaks = self.read(phased["peaks"], prefix + PHASE)
                bins = self.read(phased["spectrum"], BASE + PHASE)
                spectrum = {key(row): row for row in bins}
                self.assertEqual([key(row) for row in peaks], [(f, k) for f in range(13) for k in TONES])
                for row in peaks:
                    frame, k = key(row)
                    self.assertEqual({field: row[field] for field in BASE + PHASE}, spectrum[frame, k])
                    self.assertEqual(int(row["rank"]), 1 if k == 18 else 2)
                    if refine:
                        self.assertTrue(all(row[field] for field in FIT))
                    phase = float(row["phase_rad"])
                    self.assertTrue(-math.pi < phase <= math.pi)
                    hz, offset = TONES[k]
                    expected = math.tau * hz * (START + frame * HOP) / RATE + offset
                    self.assertAlmostEqual(math.remainder(phase - expected, math.tau), 0, delta=1e-8)
                    self.assertEqual(bool(row["instant_hz"]), frame != 0)
                only = self.export(("peaks",), "--phase", *args)
                self.assertEqual(only["peaks"], phased["peaks"])
                only = self.export(("spectrum",), "--phase", *SETTINGS, "--floor-db", -32)
                self.assertEqual(only["spectrum"], phased["spectrum"])

    def test_frequency_filter_floor_and_time_crop(self):
        def extract(*options, start=START):
            data = self.export(("peaks",), *GRID, "--start-sample", start,
                               "--phase", "--refine", *options)
            return self.read(data["peaks"], BASE + ["rank"] + FIT + PHASE)

        full = extract("--floor-db", -40)
        cropped = extract("--min-hz", 1152, "--max-hz", 2688, "--floor-db", -19)
        self.assertEqual(cropped, full)
        weaker = extract("--min-hz", 2688, "--max-hz", 2688, "--floor-db", -19)
        self.assertEqual(weaker, [dict(r, rank="1") for r in full if r["bin"] == "42"])
        later = extract("--floor-db", -19, start=START + 3 * HOP)
        by_sample = {(r["start_sample"], r["bin"]): r for r in full}
        for row in later:
            expected = by_sample[row["start_sample"], row["bin"]]
            self.assertEqual(row["phase_rad"], expected["phase_rad"])
            self.assertTrue(expected["instant_hz"])
            self.assertEqual(row["instant_hz"], "" if row["frame"] == "0" else expected["instant_hz"])

    def test_history_is_per_bin_not_previous_reported_peak(self):
        # Bin 32 is weak and outranked at frame 0, then wins. Its phase
        # history must survive suppression by ranking or by the dB floor.
        data = bytearray()
        for frame, level in enumerate((4096, 16384, 0, 16384, 16384)):
            for i in range(128):
                x = (0, level, 0, -level)[i % 4]
                if frame == 0:
                    x += round(18000 * math.cos(math.tau * i / 8))
                data.extend(struct.pack("<h", x))
        self.write(data)
        args = ("--fft", 128, "--hop", 128, "--phase")
        all_bins = self.export(("spectrum",), *args)
        spectrum = {key(r): r for r in self.read(all_bins["spectrum"], BASE + PHASE)}
        self.assertTrue(spectrum[0, 32]["phase_rad"])
        self.assertTrue(spectrum[1, 32]["instant_hz"])
        self.assertEqual(spectrum[2, 32]["phase_rad"], "")
        self.assertEqual(spectrum[3, 32]["instant_hz"], "")
        self.assertTrue(spectrum[4, 32]["instant_hz"])
        for settings in (("--top", 1, "--floor-db", -40), ("--top", 3, "--floor-db", -12)):
            with self.subTest(settings=settings):
                output = self.export(("peaks",), *args, *settings)
                found = self.read(output["peaks"], BASE + ["rank"] + PHASE)
                at_bin = {int(r["frame"]): r for r in found if r["bin"] == "32"}
                self.assertEqual(set(at_bin), {1, 3, 4})
                for frame, row in at_bin.items():
                    for field in PHASE:
                        self.assertEqual(row[field], spectrum[frame, 32][field])

    def test_endpoint_phase_and_silence(self):
        block = struct.pack("<hh", -12288, -4096) * 32
        self.write(block * 2 + bytes(len(block)))
        result = self.export(("spectrum", "peaks"), "--phase", "--fft", 64, "--hop", 64)
        rows = self.read(result["spectrum"], BASE + PHASE)
        self.assertEqual(len(rows), 3 * 33)
        for r in rows:
            frame, k = key(r)
            if frame == 2:
                self.assertEqual((r["phase_rad"], r["instant_hz"]), ("", ""))
            elif k in (0, 32):
                self.assertAlmostEqual(float(r["phase_rad"]), math.pi, delta=1e-12)
                self.assertEqual(r["instant_hz"], "")
        for r in self.read(result["peaks"], BASE + ["rank"] + PHASE):
            self.assertNotEqual(r["frame"], "2")
            self.assertEqual(r["instant_hz"], "")

    def test_phase_has_no_effect_on_any_other_export(self):
        formats = ("peaks", "spectrum", *PEERS)
        options = (*SETTINGS, "--refine", "--overlay-tracks", 2, "--floor-db", -35,
                   "--event-db", -30, "--mark-events", "--columns", 13, "--band-gain-db", -3,
                   "--log-frequency", "--max-width", 8, "--max-height", 7)
        ordinary = self.export(formats, *options)
        phased = self.export(formats, *options, "--phase")
        for name in PEERS:
            self.assertEqual(phased[name], ordinary[name], name)
        self.assertIn(b"phase_deg", phased["coherence"].splitlines()[0])
        self.assertNotIn(b"phase_rad", phased["tracks"].splitlines()[0])
        for name in ("peaks", "spectrum"):
            self.assertTrue(phased[name].splitlines()[0].endswith(b",phase_rad,instant_hz"))

    def test_phase_requires_a_measurement_table_and_preserves_existing_outputs(self):
        prior = self.root / "prior.csv"
        prior.write_bytes(b"earlier results")
        before = {p.name: (p.stat().st_ino, p.read_bytes()) for p in self.root.iterdir()}
        for flags in (("--phase",), ("--phase", "--inspect"), ("--phase", "--coherence", prior),
                      ("--phase", "--psd", prior), ("--phase", "--tracks", prior),
                      ("--phase", "--plot", "new.svg", "--overlay-tracks", 2),
                      ("--spectrum", prior, "--phase", "--refine"),
                      ("--phase", "--phase", "--peaks", prior)):
            with self.subTest(options=flags):
                suffix = () if "--inspect" in flags else ("--force",)
                self.invoke(*flags, *suffix, code=2)
                self.assertEqual({p.name: (p.stat().st_ino, p.read_bytes())
                                  for p in self.root.iterdir()}, before)
        self.invoke("--phase", "--peaks", prior, "--spectrum", "./prior.csv", "--force", code=1)
        self.assertEqual({p.name: (p.stat().st_ino, p.read_bytes())
                          for p in self.root.iterdir()}, before)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
