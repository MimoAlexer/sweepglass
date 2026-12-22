"""Measured JSON, CLI option routing, privacy and output publication semantics."""

import csv
import json
import math
from pathlib import Path
import signal
import struct
import subprocess
import sys
import tempfile
import unittest

try:
    import resource
except ImportError:
    resource = None


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
FLAG = "--summary"
GRID = ("--fft", 512, "--window", 256, "--hop", 95)
CROP = ("--start-sample", 103, "--end-sample", 1690)
ROUTE = ("--channel", "fl", "--min-hz", 256, "--max-hz", 2048)
MAIN = (*GRID, *CROP, *ROUTE, "--floor-db", -20)
PEERS = ("png", "plot", "peaks", "tracks", "features", "spectrum", "psd", "pitch",
         "events", "labels", "stereo", "coherence", "channel-stats", "waveform",
         "envelope", "delay", "bands", "band-plot", "flux", "onsets", "onset-labels",
         "harmonics", "notes", "note-labels", "midi", "cues", "audio", "aligned-audio",
         "noise-profile", "band-audio", "residual-audio")


def recording(*, bad_tail=False, silent=False):
    # The last selected sample falls outside all complete windows.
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
        if i == 1689:
            left = -2048
        if silent:
            left = right = 0
        pad = int(bad_tail and i == 1689)
        data.extend(struct.pack("<hh", (round(left) << 4) | pad, round(right) << 4))
    body = b"WAVEfmt " + struct.pack("<I", len(fmt)) + fmt
    body += b"data" + struct.pack("<I", len(data)) + data
    return b"RIFF" + struct.pack("<I", len(body)) + body


def unique_keys(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate JSON key")
    return result


def finite_number(text):
    value = float(text)
    if not math.isfinite(value):
        raise ValueError("invalid JSON number: " + text)
    return value


def rows(data):
    return list(csv.DictReader(data.decode().splitlines()))


class SummaryCliTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="private_Q94 ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / 'capture_D25 "project".wav'
        self.source.write_bytes(recording())

    def snapshot(self):
        return {p.name: (p.stat().st_ino, p.stat().st_mtime_ns, p.read_bytes())
                for p in self.root.iterdir()}

    def invoke(self, *args, code=0, source=None, prefix=()):
        before = self.snapshot() if code else None
        cmd = [*prefix, BINARY, source or self.source, *args]
        result = subprocess.run(list(map(str, cmd)), cwd=self.root, capture_output=True, timeout=20)
        if prefix and result.returncode == 77:
            self.skipTest("child process file limits unavailable")
        self.assertEqual(result.returncode, code, f"{cmd!r}\n{result.stderr}")
        if code or "--quiet" in args:
            self.assertEqual(result.stdout, b"")
        if code:
            self.assertEqual(self.snapshot(), before)
            self.assertIn(b"sweepglass:", result.stderr)
            return result.stderr.decode()
        self.assertEqual(result.stderr, b"")
        return result.stdout.decode()

    def summary(self, *args):
        result = self.invoke(FLAG, *args)
        for needle in ("private_Q94", "capture_D25", "room_H07", "output_A91"):
            self.assertNotIn(needle, result)
        return json.loads(result, object_pairs_hook=unique_keys, parse_constant=finite_number,
                          parse_float=finite_number)

    def test_standalone_measures_every_sample_but_only_complete_frames(self):
        before = self.snapshot()
        report = self.summary(*MAIN)
        self.assertEqual(self.snapshot(), before)
        plan = json.loads(self.invoke(*MAIN, "--inspect"))
        for key in ("version", "sample_rate_hz", "channel", "selection", "stft", "signal", "band", "peaks"):
            self.assertIn(key, report)
        self.assertEqual(report["version"], plan["version"])
        self.assertEqual((report["sample_rate_hz"], report["channel"]), (8192, "FL"))
        for key in ("start_sample", "end_sample_exclusive", "samples"):
            self.assertEqual(report["selection"][key], plan["selection"][key])
        for key in ("fft", "window_samples", "hop", "frames", "ignored_tail_samples", "padded_samples"):
            self.assertEqual(report["stft"][key], plan["stft"][key])
        self.assertEqual(report["stft"]["ignored_tail_samples"], 1)
        self.assertEqual(report["signal"]["peak_sample"], 1689)
        self.assertEqual(report["signal"]["peak"], 1)
        shortened = self.summary(*GRID, *ROUTE, "--floor-db", -20,
                                 "--start-sample", 103, "--end-sample", 1689)
        self.assertLess(shortened["signal"]["peak"], 1)
        self.assertEqual(shortened["band"], report["band"])
        self.assertEqual(shortened["peaks"], report["peaks"])
        self.assertEqual(self.summary(*GRID, "--channel", "side")["channel"], "side")
        self.assertEqual(self.summary(*GRID, "--channel", 2)["channel"], "2")
        self.assertEqual(self.summary()["channel"], "mix")

    def test_silence_padded_selection_and_null_fields(self):
        self.source.write_bytes(recording(silent=True))
        report = self.summary(*GRID, "--start-sample", 130, "--end-sample", 143)
        self.assertEqual(report["selection"]["samples"], 13)
        self.assertEqual(report["stft"]["frames"], 1)
        self.assertEqual(report["stft"]["padded_samples"], 243)
        self.assertEqual(report["stft"]["ignored_tail_samples"], 0)
        self.assertEqual(report["signal"]["zero_samples"], 13)
        for key in ("rms_dbfs", "peak_dbfs", "crest_db"):
            self.assertIsNone(report["signal"][key])
        for key in ("minimum", "maximum", "dc_offset", "rms", "ac_rms", "peak"):
            self.assertEqual(report["signal"][key], 0)
        for key in ("rms_dbfs", "centroid_hz", "bandwidth_hz", "rolloff_hz", "flatness"):
            self.assertIsNone(report["band"][key])
        self.assertEqual(report["band"]["mean_power"], 0)
        self.assertEqual(report["band"]["rms"], 0)
        self.assertEqual(report["peaks"], [])

    def test_aggregate_peak_controls_do_not_change_band_or_time_statistics(self):
        default = self.summary(*MAIN)
        self.assertEqual([p["bin"] for p in default["peaks"]], [32, 96])
        for controls, bins in (
            (("--top", 1), [32]),
            (("--floor-db", -11), [32]),
            (("--floor-db", -1), []),
            (("--floor-db", -20, "--peak-spacing-hz", 1024), [32, 96]),
            (("--floor-db", -20, "--peak-spacing-hz", 1024.1), [32]),
            (("--floor-db", -20, "--prominence-db", 240), []),
        ):
            with self.subTest(controls=controls):
                floor = () if "--floor-db" in controls else ("--floor-db", -20)
                report = self.summary(*GRID, *CROP, *ROUTE, *floor, *controls)
                self.assertEqual([p["bin"] for p in report["peaks"]], bins)
                for section in ("band", "signal"):
                    self.assertEqual(report[section], default[section])

    def test_all_file_exports_are_identical_and_agree_with_json(self):
        room = self.root / "room_H07.wav"
        room.write_bytes(recording())
        files = {name: self.root / ("output_A91." + name) for name in PEERS}
        self.assertEqual(len(files), 31)
        flags = [x for name, path in files.items() for x in ("--" + name, path)]
        args = (*MAIN, "--noise-file", room, "--noise-channel", 1, "--noise-range", "1907:2835",
                "--noise-estimator", "robust", "--fundamental-hz", 256, "--phase", "--refine",
                "--mark-events", "--mark-onsets", "--mark-cues", "--embed-cues", "notes",
                "--overlay-tracks", 2, "--columns", 21, "--max-width", 12)
        self.invoke(*args, *flags, "--quiet")
        baseline = {name: path.read_bytes() for name, path in files.items()}
        report = self.summary(*args, *flags, "--force")
        for name, path in files.items():
            self.assertEqual(path.read_bytes(), baseline[name], name)
        self.assertEqual(report, self.summary(*MAIN))
        stats = rows(baseline["channel-stats"])[0]
        for key in ("minimum", "maximum", "dc_offset", "rms", "rms_dbfs", "ac_rms", "peak",
                    "peak_dbfs", "peak_sample", "zero_samples", "crest_db"):
            self.assertAlmostEqual(report["signal"][key], float(stats[key]), delta=1e-12, msg=key)
        density = {int(row["bin"]): row for row in rows(baseline["psd"])}
        band = report["band"]
        self.assertEqual((band["first_bin"], band["last_bin"]), (min(density), max(density)))
        power = math.fsum(float(row["mean_power"]) for row in density.values())
        self.assertAlmostEqual(band["mean_power"], power, delta=1e-12)
        self.assertAlmostEqual(band["rms"], math.sqrt(power), delta=1e-12)
        self.assertAlmostEqual(band["rms_dbfs"], 10 * math.log10(power), delta=1e-11)
        for key in ("centroid_hz", "bandwidth_hz", "rolloff_hz", "flatness"):
            self.assertTrue(math.isfinite(band[key]), key)
        spectrum = rows(baseline["spectrum"])
        for index, peak in enumerate(report["peaks"], 1):
            self.assertEqual(peak["rank"], index)
            row = density[peak["bin"]]
            for key in ("frequency_hz", "max_amplitude", "max_frame", "max_time_s"):
                self.assertAlmostEqual(peak[key], float(row[key]), delta=1e-12, msg=key)
            values = [float(r["amplitude"]) for r in spectrum if r["bin"] == row["bin"]]
            amplitude = math.sqrt(math.fsum(x*x for x in values) / len(values))
            self.assertAlmostEqual(peak["rms_amplitude"], amplitude, delta=1e-12)
            self.assertAlmostEqual(peak["dbfs"], 20 * math.log10(amplitude), delta=1e-11)

    def test_usage_and_preflight_errors_never_emit_json(self):
        self.assertIn(FLAG, subprocess.check_output([BINARY, "--help"], text=True, timeout=10))
        for args in ((FLAG,), ("--quiet",), ("--inspect",), ("--force",),
                     ("--quiet", "--peaks", "out"), ("--inspect", "--png", "out"),
                     ("--peak-spacing-hz", 5000), ("--prominence-db", -1), ("--top", 0)):
            with self.subTest(options=args):
                self.invoke(FLAG, *args, code=2)
        prior = self.root / "old.csv"
        prior.write_bytes(b"previous measurements")
        self.invoke(FLAG, "--features", prior, "--audio", "new", code=1)
        self.invoke(FLAG, "--features", prior, "--png", "./old.csv", "--force", code=1)
        self.invoke(FLAG, "--features", self.source, "--force", code=1)
        self.invoke(FLAG, "--png", "none/new.png", "--features", prior, "--force", code=1)
        self.invoke(FLAG, source="missing.wav", code=1)

    def test_malformed_pcm_in_ignored_tail_prevents_publication(self):
        self.source.write_bytes(recording(bad_tail=True))
        prior = self.root / "features.csv"
        self.invoke(*MAIN, "--features", prior, "--quiet")
        for also in ((), ("--features", prior, "--png", "new.png", "--force")):
            error = self.invoke(*MAIN, FLAG, *also, code=1)
            self.assertIn("1689", error)
        self.summary(*GRID, *ROUTE, "--start-sample", 103, "--end-sample", 1689)

    @unittest.skipUnless(hasattr(resource, "RLIMIT_FSIZE") and hasattr(signal, "SIGXFSZ"),
                         "requires POSIX file size limits")
    def test_buffered_csv_failure_during_commit_does_not_print_summary(self):
        # Keep the table below a typical stdio buffer. Limit only this
        # child so that the final buffered byte fails during close.
        launcher = """
import os, resource, signal, sys
try:
    n = int(sys.argv[1])
    signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
    resource.setrlimit(resource.RLIMIT_FSIZE, (n, n))
except (ValueError, OSError):
    sys.exit(77)
os.execv(sys.argv[2], sys.argv[2:])
"""
        target = self.root / "short.csv"
        labels = self.root / "short.txt"
        args = (*GRID, "--end-sample", 256, "--features", target, "--labels", labels, "--force")
        self.summary(*args)
        limit = target.stat().st_size - 1
        self.assertGreater(limit, labels.stat().st_size)
        target.write_bytes(b"prior table")
        labels.write_bytes(b"prior labels")
        prefix = (sys.executable, "-B", "-c", launcher, limit)
        self.invoke(FLAG, *args, prefix=prefix, code=1)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
