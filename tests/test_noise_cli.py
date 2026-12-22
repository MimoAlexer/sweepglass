"""End-to-end routing, isolation and safety tests for learned noise reduction."""

import csv
import json
import math
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
HEADER = "bin,frequency_hz,mean_power,rms,rms_dbfs"
GRID = ("--fft", 512, "--window", 256, "--hop", 95)
CROP = ("--start-sample", 103, "--end-sample", 1690)
BAND = ("--min-hz", 256, "--max-hz", 1024)
REF = ("--noise-range", "1907:2835")
PROFILE = ("--noise-profile", "profile.csv")
FILTER = ("--band-audio", "reduced.wav")
PEERS = ("png", "plot", "peaks", "tracks", "features", "spectrum", "psd", "pitch",
         "events", "labels", "stereo", "coherence", "channel-stats", "waveform",
         "envelope", "delay", "bands", "band-plot", "flux", "onsets", "onset-labels",
         "harmonics", "notes", "note-labels", "midi", "cues", "audio", "aligned-audio")


def recording(bad_sample=None):
    # A 12-in-16 stereo source. The later noise reference has the same
    # interference as the main selection on FL and complete silence on FR.
    fmt = struct.pack("<HHIIHHHHI", 0xfffe, 2, 8192, 32768, 4, 16, 22, 12, 3)
    fmt += bytes.fromhex("01000000 0000 1000 8000 00aa00389b71")
    data = bytearray()
    for i in range(3200):
        t = math.tau * i / 8192
        left = 660 * math.sin(512 * t)
        right = 0
        if i < 1907:
            left += 500 * math.cos(1536 * t)
            right = 410 * math.sin(768 * t)
        data.extend(struct.pack("<hh", (round(left) << 4) | int(i == bad_sample), round(right) << 4))
    body = b"WAVEfmt " + struct.pack("<I", len(fmt)) + fmt
    body += b"data" + struct.pack("<I", len(data)) + data
    return b"RIFF" + struct.pack("<I", len(body)) + body


class NoiseCliTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="noise cli ")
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

    def export(self, names, *args):
        with tempfile.TemporaryDirectory(dir=self.root) as folder:
            paths = {name: Path(folder) / name for name in names}
            flags = [item for name, path in paths.items() for item in ("--" + name, path)]
            self.invoke(*args, *flags, "--quiet")
            self.assertEqual(set(Path(folder).iterdir()), set(paths.values()))
            return {name: path.read_bytes() for name, path in paths.items()}

    def test_absolute_reference_plan_and_read_only_inspection(self):
        basic = (*GRID, *CROP, *BAND, "--inspect")
        original = json.loads(self.invoke(*basic))
        self.assertNotIn("noise_reference", original)
        self.assertNotIn("noise_profile_rows", original["csv"])
        for bounds, start, end, frames, tail, factor, reduction in (
            ("1907:2835", 1907, 2835, 8, 7, 1, 18),
            ("0:256", 0, 256, 1, 0, 0, 120),
            ("2944:3200", 2944, 3200, 1, 0, 100, 0),
            ("0:3200", 0, 3200, 31, 94, .875, 6.25),
        ):
            extra = () if bounds == REF[1] else ("--noise-factor", factor, "--reduction-db", reduction)
            plan = json.loads(self.invoke(*basic, "--noise-range", bounds, *extra))
            self.assertEqual(plan.pop("noise_reference"), {
                "start_sample": start, "end_sample_exclusive": end, "frames": frames,
                "ignored_tail_samples": tail, "noise_factor": factor, "reduction_db": reduction,
            })
            self.assertEqual(plan["csv"].pop("noise_profile_rows"), 49)
            self.assertEqual(plan, original)

    def test_standalone_profile_uses_reference_not_crop_and_honors_channel(self):
        summary = self.invoke(*GRID, *REF, *BAND, "--channel", "FL", *PROFILE)
        self.assertIn(PROFILE[1], summary)
        table = (self.root / PROFILE[1]).read_bytes()
        self.assertEqual(table.splitlines()[0].decode(), HEADER)
        rows = list(csv.DictReader(table.decode().splitlines()))
        self.assertEqual([int(r["bin"]) for r in rows], list(range(16, 65)))
        self.assertEqual([float(r["frequency_hz"]) for r in rows], list(range(256, 1025, 16)))
        self.assertEqual(max(rows, key=lambda r: float(r["mean_power"]))["bin"], "32")
        # Crop is earlier than the reference. The last seven reference
        # samples are outside its last complete window and can be discarded.
        profile = ("noise-profile",)
        for bounds in (REF[1], "1907:2828"):
            actual = self.export(profile, *GRID, *CROP, *BAND, "--channel", 1, "--noise-range", bounds)
            self.assertEqual(actual["noise-profile"], table)
        # A one-sample main selection still learns the full reference. The
        # controls affect synthesis only, so the profile stays unchanged.
        tiny = self.export(("noise-profile", "band-audio"), *GRID, *BAND, *REF,
                           "--channel", 1, "--start-sample", 20, "--end-sample", 21,
                           "--reduction-db", 7.5, "--noise-factor", .25)
        self.assertEqual(tiny["noise-profile"], table)
        self.assertEqual(len(tiny["band-audio"]), 48)
        silent = self.export(profile, *GRID, *CROP, *BAND, *REF, "--channel", "FR")
        rows = list(csv.DictReader(silent["noise-profile"].decode().splitlines()))
        self.assertEqual(len(rows), 49)
        for row in rows:
            self.assertEqual((float(row["mean_power"]), float(row["rms"]), row["rms_dbfs"]),
                             (0, 0, "-inf"))
        # The synthesis hop limit applies to WAVs only.
        whole = self.export(profile, "--fft", 512, "--window", 256, "--hop", 256, *REF)
        self.assertEqual(len(whole["noise-profile"].splitlines()), 258)

    def test_rewind_preserves_meters_charts_and_all_other_exports(self):
        args = (*GRID, *CROP, "--channel", "FL", "--max-width", 12, "--columns", 23,
                "--fundamental-hz", 256, "--mark-events", "--mark-onsets", "--mark-cues",
                "--overlay-tracks", 2, "--phase", "--refine")
        baseline = self.export((*PEERS, "band-audio"), *args)
        self.assertEqual(baseline["band-audio"], baseline["audio"])
        combined = self.export((*PEERS, "band-audio", "noise-profile"), *args, *REF)
        for name in PEERS:
            self.assertEqual(combined[name], baseline[name], name)
        stats = list(csv.DictReader(combined["channel-stats"].decode().splitlines()))
        self.assertEqual([int(row["samples"]) for row in stats], [1587, 1587])
        self.assertNotEqual(combined["band-audio"], baseline["audio"])
        simple = (*GRID, *CROP, "--channel", 1, *REF)
        filtered = self.export(("band-audio",), *simple, "--reduction-db", 18, "--noise-factor", 1)
        self.assertEqual(filtered["band-audio"], combined["band-audio"])
        independent = self.export(("noise-profile",), *simple)
        self.assertEqual(combined["noise-profile"], independent["noise-profile"])

    def test_disabled_reduction_is_bit_exact_with_or_without_band_selection(self):
        outputs = ("band-audio",)
        for band in ((), (*BAND, "--band-gain-db", -4.5)):
            args = (*GRID, *CROP, "--channel", "side", *band)
            original = self.export(outputs, *args)
            for option in ("--noise-factor", "--reduction-db"):
                with self.subTest(band=band, disabled=option):
                    self.assertEqual(self.export(outputs, *args, *REF, option, 0), original)
            active = self.export(outputs, *args, *REF, "--noise-factor", 100, "--reduction-db", 120)
            self.assertNotEqual(active["band-audio"], original["band-audio"])

    def test_malformed_pcm_only_in_decoded_windows(self):
        args = (*GRID, *CROP, "--channel", 1)
        protected = self.root / PROFILE[1]
        protected.write_bytes(b"prior profile")
        # A malformed low bit in a later reference is invisible to ordinary
        # cropped exports and inspection, but fatal if used to learn noise.
        self.source.write_bytes(recording(2107))
        self.export(("audio", "channel-stats", "band-audio"), *args)
        self.invoke(*args, *REF, "--inspect")
        for outputs in (PROFILE, FILTER, (*PROFILE, *FILTER, "--channel-stats", "meters.csv")):
            error = self.invoke(*args, *REF, *outputs, "--force", "--quiet", code=1)
            self.assertIn("2107", error)
        # A profile on its own should never scan the earlier main crop.
        self.source.write_bytes(recording(407))
        good = self.export(("noise-profile",), *args, *REF)
        self.invoke(*args, *REF, *PROFILE, "--audio", "audio.wav", "--force", code=1)
        # The final partial hop does not contribute to any reference frame.
        self.source.write_bytes(recording(2830))
        self.assertEqual(self.export(("noise-profile",), *args, *REF), good)

    def test_cli_dependencies_ranges_and_finite_controls(self):
        help_text = subprocess.check_output([BINARY, "--help"], text=True, timeout=10)
        for flag in ("--noise-range", "--noise-profile", "--noise-factor", "--reduction-db"):
            self.assertIn(flag, help_text)
        for args in (
            REF, PROFILE, (*REF, "--audio", "a.wav"), (*PROFILE, "--inspect", *REF),
            (*REF, "--noise-profile"), (*REF, "--noise-profile", ""),
            (*REF, *FILTER, *REF), (*REF, *PROFILE, "--noise-profile", "another"),
            (*FILTER, "--noise-range"),
        ):
            with self.subTest(options=args):
                self.invoke(*GRID, *args, code=2)
        bad_ranges = ("", ":", ":512", "256:", "0", "0:256:512", "0,256", "0.0:256", "0:1e3",
                      "0:256x", "-1:511", "500:400", "2:2", "0:255", "2944:3201",
                      "0:18446744073709551616")
        for value in bad_ranges:
            with self.subTest(bounds=value):
                self.invoke(*GRID, "--inspect", "--noise-range", value, code=2)
        for flag, maximum in (("--noise-factor", 100), ("--reduction-db", 120)):
            for args in (FILTER, ("--inspect",), (*REF, *PROFILE), (*REF, *FILTER, flag, 2)):
                with self.subTest(flag=flag, args=args):
                    self.invoke(*GRID, *args, flag, 1, code=2)
            for value in ("", "inf", "nan", "2dB", "-0.001", maximum + .001):
                with self.subTest(flag=flag, value=value):
                    self.invoke(*GRID, *REF, *FILTER, *PROFILE, flag, value, code=2)

    def test_destinations_and_failed_group_preserve_existing_files(self):
        prior = self.root / PROFILE[1]
        prior.write_bytes(b"original profile")
        common = (*GRID, *REF, "--quiet")
        self.invoke(*common, *PROFILE, *FILTER, code=1)
        for args in (
            ("--noise-profile", self.source, *FILTER),
            (*PROFILE, "--band-audio", "./profile.csv"),
            (*PROFILE, "--features", "./profile.csv"),
            (*PROFILE, "--band-audio", "nowhere/reduced.wav"),
            ("--noise-profile", "nowhere/new.csv", *FILTER),
        ):
            with self.subTest(output=args):
                self.invoke(*common, "--force", *args, code=1)
        self.invoke(*common, *PROFILE, *FILTER, "--force")
        self.assertEqual(prior.read_text().splitlines()[0], HEADER)
        self.assertEqual((self.root / FILTER[1]).read_bytes()[:4], b"RIFF")


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
