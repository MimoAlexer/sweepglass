"""Opt-in reassigned coordinates through the native CSV and summary CLI."""

import csv
import json
import math
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
import wave


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
FLAG = "--reassign"
BASE = "frame,start_sample,time_s,bin,frequency_hz,amplitude,dbfs"
COLUMNS = ("reassigned_offset_samples", "reassigned_time_s", "reassigned_hz")
BOTH = ("spectrum", "peaks")
GRID = ("--fft", 512, "--window", 256, "--hop", 95)
CROP = ("--start-sample", 103, "--end-sample", 1690)
ROUTE = ("--channel", "fl", "--min-hz", 256, "--max-hz", 2048)
MAIN = (*GRID, *CROP, *ROUTE, "--floor-db", -20)
PEERS = ("png", "plot", "peaks", "tracks", "features", "spectrum", "psd", "pitch",
         "events", "labels", "stereo", "coherence", "channel-stats", "waveform",
         "envelope", "delay", "bands", "band-plot", "flux", "onsets", "onset-labels",
         "harmonics", "notes", "note-labels", "midi", "cues", "audio", "aligned-audio",
         "noise-profile", "band-audio", "residual-audio")


def recording():
    fmt = struct.pack("<HHIIHHHHI", 0xfffe, 2, 8192, 32768, 4, 16, 22, 12, 3)
    fmt += bytes.fromhex("01000000 0000 1000 8000 00aa00389b71")
    data = bytearray()
    for i in range(3200):
        t = math.tau * i / 8192
        left = 660 * math.sin(512 * t)
        right = 0
        if i < 1907:
            left += 500 * math.cos(1536 * t) + ((i * 47 + i * i) % 23) - 11
            right = 410 * math.sin(768 * t)
        data.extend(struct.pack("<hh", round(left) << 4, round(right) << 4))
    body = b"WAVEfmt " + struct.pack("<I", len(fmt)) + fmt
    body += b"data" + struct.pack("<I", len(data)) + data
    return b"RIFF" + struct.pack("<I", len(body)) + body


def rows(data):
    return list(csv.DictReader(data.decode().splitlines()))


def coordinates(row):
    return tuple(row[name] for name in COLUMNS)


class ReassignCliTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="coordinates cli ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "microphone.wav"
        self.source.write_bytes(recording())

    def snapshot(self):
        state = {}
        for path in self.root.iterdir():
            stat = path.stat()
            data = path.read_bytes()
            state[path.name] = stat.st_ino, stat.st_size, stat.st_mtime_ns, data
        return state

    def invoke(self, *args, code=0):
        before = self.snapshot() if code or "--inspect" in args else None
        cmd = [BINARY, self.source, *args]
        p = subprocess.run(list(map(str, cmd)), cwd=self.root, capture_output=True,
                           text=True, timeout=20)
        self.assertEqual(p.returncode, code, f"{cmd!r}\n{p.stderr}")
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

    def export(self, names, *args, summary=False):
        with tempfile.TemporaryDirectory(dir=self.root) as folder:
            paths = {name: Path(folder) / name for name in names}
            flags = [item for name, path in paths.items() for item in ("--" + name, path)]
            text = self.invoke(*args, *flags, "--summary" if summary else "--quiet")
            self.assertEqual(set(Path(folder).iterdir()), set(paths.values()))
            data = {name: path.read_bytes() for name, path in paths.items()}
            return (data, text) if summary else data

    def mono(self, values, bits=16):
        with wave.open(str(self.source), "wb") as stream:
            stream.setparams((1, bits // 8, 8192, 0, "NONE", "not compressed"))
            stream.writeframes(struct.pack(f"<{len(values)}" + ("h" if bits == 16 else "i"), *values))

    def check_table(self, before, after):
        header = before.splitlines()[0] + b"," + ",".join(COLUMNS).encode()
        self.assertEqual(after.splitlines()[0], header)
        restored = b"".join(row.rsplit(b",", 3)[0] + b"\n" for row in after.splitlines())
        self.assertEqual(restored, before)
        for row in rows(after):
            coord = coordinates(row)
            if coord == ("", "", ""):
                continue
            offset, seconds, frequency = map(float, coord)
            self.assertTrue(0 <= offset < 256)
            self.assertTrue(0 <= frequency <= 4096)
            self.assertAlmostEqual(seconds, (int(row["start_sample"]) + offset) / 8192,
                                   delta=1e-13)

    def test_standalone_csv_headers_and_quiet_mode(self):
        for name, header in (("spectrum", BASE), ("peaks", BASE + ",rank")):
            old = self.export((name,), *MAIN)[name]
            self.assertEqual(old.splitlines()[0].decode(), header)
            new = self.export((name,), FLAG, *MAIN)[name]
            self.check_table(old, new)
            combined = self.export(BOTH, *MAIN, FLAG)
            self.assertEqual(new, combined[name])
            self.assertTrue(any(all(coordinates(row)) for row in rows(new)))

    def test_every_other_export_and_summary_stay_byte_identical(self):
        args = (*MAIN, "--phase", "--refine", "--prominence-db", 1,
                "--noise-range", "1907:2835", "--noise-estimator", "robust",
                "--fundamental-hz", 256, "--overlay-tracks", 2, "--embed-cues", "notes",
                "--mark-events", "--mark-onsets", "--mark-cues", "--columns", 21)
        old, summary = self.export(PEERS, *args, summary=True)
        new, measured = self.export(PEERS, FLAG, *args, summary=True)
        self.assertTrue(json.loads(summary)["peaks"])
        self.assertEqual(measured, summary)
        for key in PEERS:
            if key not in BOTH:
                self.assertEqual(new[key], old[key], key)
        phase = ",phase_rad,instant_hz"
        fit = ",rank,estimated_hz,estimated_amplitude,estimated_dbfs"
        for name, prefix in (("spectrum", BASE + phase), ("peaks", BASE + fit + phase + ",prominence_db")):
            self.assertEqual(old[name].splitlines()[0].decode(), prefix)
            self.check_table(old[name], new[name])
        spectrum = {(r["frame"], r["bin"]): r for r in rows(new["spectrum"])}
        peaks = rows(new["peaks"])
        self.assertTrue(peaks)
        for peak in peaks:
            self.assertTrue(all(coordinates(peak)))
            self.assertEqual(coordinates(peak), coordinates(spectrum[peak["frame"], peak["bin"]]))

    def test_frequency_crop_selects_source_bin_not_reassigned_frequency(self):
        self.mono([0, 16384, 0, -16384] * 128)
        flags = (FLAG, "--window", 128, "--fft", 256, "--hop", 53, "--start-sample", 17,
                 "--end-sample", 420, "--floor-db", -24)
        full = rows(self.export(("spectrum",), *flags)["spectrum"])
        cropped = self.export(("spectrum",), *flags, "--min-hz", 2112, "--max-hz", 2112)
        selected = rows(cropped["spectrum"])
        self.assertEqual(selected, [row for row in full if row["bin"] == "66"])
        self.assertEqual(len(selected), 6)
        for row in selected:
            offset, seconds, frequency = map(float, coordinates(row))
            self.assertAlmostEqual(seconds, (int(row["start_sample"]) + offset) / 8192, delta=1e-13)
            self.assertAlmostEqual(frequency, 2048, delta=1e-8)
            self.assertEqual(float(row["frequency_hz"]), 2112)

    def test_floor_uses_printed_unrefined_db_inclusively(self):
        self.mono([x for level in (137, 100000007, 1 << 30, 0)
                   for x in [0, level, 0, -level] * 64], bits=32)
        grid = ("--fft", 256, "--hop", 256, "--min-hz", 2048, "--max-hz", 2048,
                "--phase", "--refine", FLAG)
        initial = self.export(BOTH, *grid, "--floor-db", -240)
        original = rows(initial["spectrum"])
        self.assertEqual(len(original), 4)
        self.assertEqual(coordinates(original[-1]), ("", "", ""))
        for row in original[:-1]:
            db = float(row["dbfs"])
            self.assertTrue(all(coordinates(row)))
            for threshold in (row["dbfs"], math.nextafter(db, -math.inf), math.nextafter(db, math.inf)):
                with self.subTest(db=db, floor=threshold):
                    data = self.export(BOTH, *grid, "--floor-db", threshold)
                    current = rows(data["spectrum"])
                    self.assertEqual(len(current), 4)
                    selected = [a for a in original if float(a["dbfs"]) >= float(threshold)]
                    self.assertEqual([r["frame"] for r in rows(data["peaks"])],
                                     [r["frame"] for r in selected])
                    for prior, actual in zip(original, current):
                        expected = coordinates(prior) if prior in selected else ("", "", "")
                        self.assertEqual(coordinates(actual), expected)

    def test_invalid_estimates_blank_all_three_coordinates(self):
        def measure(samples, k):
            self.mono(samples)
            data = self.export(("spectrum",), FLAG, "--window", 64, "--fft", 128, "--floor-db", -180)
            row = rows(data["spectrum"])[k]
            self.assertGreater(float(row["dbfs"]), -180)
            return coordinates(row)

        # Same-phase impulses with opposite signs at bin 32. The weighted
        # time lies past the real 22 samples but within the padded window.
        short = [0] * 22
        short[16], short[20] = -12500, 12000
        extended = measure(short + [0] * 42, 32)
        self.assertTrue(22 < float(extended[0]) < 64)
        self.assertEqual(measure(short, 32), ("", "", ""))
        # Near cancellation at bin 1 makes frequency exceed Nyquist.
        self.assertEqual(measure([0, 24000, -6000] + [0] * 61, 1), ("", "", ""))

    def test_help_option_dependencies_and_destination_safety(self):
        self.assertIn(FLAG, subprocess.check_output([BINARY, "--help"], text=True, timeout=10))
        for args in ((), ("--summary",), ("--inspect",), ("--tracks", "new"), ("--png", "new"),
                     ("--plot", "new", "--overlay-tracks", 1), ("--spectrum", "new", FLAG),
                     ("--peaks", "new", "--quiet", "--summary")):
            with self.subTest(args=args):
                self.invoke(FLAG, *args, code=2)
        prior = self.root / "old.csv"
        prior.write_bytes(b"old measurements")
        self.invoke(FLAG, "--spectrum", prior, "--peaks", "new", code=1)
        self.invoke(FLAG, "--peaks", prior, "--spectrum", "./old.csv", "--force", code=1)
        self.invoke(FLAG, "--peaks", self.source, "--force", "--summary", code=1)
        self.invoke(FLAG, "--spectrum", prior, "--peaks", "missing/new", "--force", code=1)
        output = self.invoke(FLAG, *MAIN, "--spectrum", prior, "--force")
        self.assertIn(prior.name, output)
        self.assertTrue(prior.read_text().splitlines()[0].endswith(",".join(COLUMNS)))


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
