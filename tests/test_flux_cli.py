"""Flux and onset CSV contracts, CLI controls and export safety."""

import csv
import io
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
import wave


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
HEADER = ("frame,start_sample,time_s,rise,rise_dbfs,fall,fall_dbfs,change,change_dbfs,"
          "rise_bin,rise_hz").split(",")
GRID = ("--fft", 64, "--hop", 64, "--channel", 1)
PEERS = ("png", "plot", "peaks", "tracks", "features", "spectrum", "psd", "pitch",
         "events", "labels", "stereo", "coherence", "channel-stats", "audio", "band-audio",
         "waveform", "envelope", "delay", "aligned-audio", "bands", "band-plot")


class FluxCliTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="sweepglass flux ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "pulses.wav"
        # Equal rises two frames apart, a quiet pulse, then a louder pulse.
        levels = (0, 16384, 0, 16384, 0, 256, 0, 24576, 0, 16384)
        with wave.open(str(self.source), "wb") as wav:
            wav.setnchannels(2)
            wav.setsampwidth(2)
            wav.setframerate(8192)
            wav.writeframes(b"".join(struct.pack("<hh", x, 0) for level in levels
                                     for x in (0, level, 0, -level) * 16))

    def snapshot(self):
        return {p.name: (p.stat().st_ino, p.stat().st_mtime_ns, p.read_bytes())
                for p in self.root.iterdir()}

    def invoke(self, *args, code=0):
        before = self.snapshot() if code or "--inspect" in args else None
        p = subprocess.run(list(map(str, [BINARY, self.source, *args])), cwd=self.root,
                           capture_output=True, text=True, timeout=12)
        self.assertEqual(p.returncode, code, f"{args!r}\n{p.stderr}")
        if before is not None:
            self.assertEqual(self.snapshot(), before)
        if code or "--quiet" in args:
            self.assertEqual(p.stdout, "")
        if code:
            self.assertIn("sweepglass:", p.stderr)
            self.assertNotIn(".sweepglass-", p.stderr)
        else:
            self.assertEqual(p.stderr, "")
        return p.stdout

    def export(self, names, *args):
        with tempfile.TemporaryDirectory(dir=self.root) as folder:
            paths = {name: Path(folder) / name for name in names}
            flags = [item for name, path in paths.items() for item in ("--" + name, path)]
            self.invoke(*args, *flags, "--quiet")
            self.assertEqual(set(Path(folder).iterdir()), set(paths.values()))
            return {name: path.read_bytes() for name, path in paths.items()}

    def rows(self, data):
        reader = csv.DictReader(io.StringIO(data.decode("ascii")))
        self.assertEqual(reader.fieldnames, HEADER)
        rows = list(reader)
        self.assertTrue(all(None not in row and None not in row.values() for row in rows))
        return rows

    def test_standalone_default_combined_and_summary(self):
        help_text = subprocess.check_output([BINARY, "--help"], text=True, timeout=10)
        for flag in ("--flux", "--onsets", "--onset-db", "--onset-radius"):
            self.assertIn(flag, help_text)
        baseline = {}
        for name, summary in (("flux", "10 flux rows"), ("onsets", "2 onsets")):
            path = self.root / (name + " only.csv")
            text = self.invoke(*GRID, "--" + name, path)
            self.assertIn(summary, text)
            self.assertIn(path.name, text)
            baseline[name] = path.read_bytes()
        self.assertEqual(self.export(("flux", "onsets"), *GRID, "--onset-db", -30,
                                     "--onset-radius", 2), baseline)
        flux = self.rows(baseline["flux"])
        self.assertEqual([int(r["frame"]) for r in flux], list(range(10)))
        self.assertEqual([flux[0][key] for key in HEADER[3:]], [""] * 8)
        self.assertEqual(self.rows(baseline["onsets"]), [flux[1], flux[7]])
        text = self.invoke(*GRID, "--end-sample", 1, "--flux", "one", "--onsets", "none")
        self.assertIn("1 flux row ", text)
        self.assertIn("0 onsets", text)
        self.assertEqual(self.rows((self.root / "none").read_bytes()), [])
        self.assertIn("1 onset ", self.invoke(*GRID, "--onsets", "single", "--onset-radius", 4096))

    def test_onset_controls_filter_rows_without_changing_flux(self):
        ref = self.export(("flux",), *GRID)["flux"]
        rows = self.rows(ref)
        for db, radius, indices in ((-240, 0, [1, 3, 5, 7, 9]), (-30, 0, [1, 3, 7, 9]),
                                    (-30, 2, [1, 7]), (-240, 4096, [7]), (0, 0, [])):
            with self.subTest(db=db, radius=radius):
                flags = (*GRID, "--onset-db", db, "--onset-radius", radius)
                result = self.export(("flux", "onsets"), *flags)
                self.assertEqual(result["flux"], ref)
                self.assertEqual(self.rows(result["onsets"]), [rows[i] for i in indices])
                self.assertEqual(self.export(("onsets",), *flags)["onsets"], result["onsets"])

    def test_inspect_bound_includes_short_selections_and_default_radius(self):
        for samples, radius in ((1, 0), (79, 4096), (128, 2), (320, 1),
                                (533, 2), (640, 0), (640, 4096), (640, None)):
            with self.subTest(samples=samples, radius=radius):
                flags = () if radius is None else ("--onset-radius", radius, "--onset-db", -240)
                plan = json.loads(self.invoke(*GRID, "--inspect", "--end-sample", samples, *flags))
                frames, r = max(1, samples // 64), 2 if radius is None else radius
                self.assertEqual(plan["csv"]["flux_rows"], frames)
                self.assertEqual(plan["csv"]["onset_rows_upper_bound"], (frames - 1 + r) // (r + 1))

    def test_coexports_preserve_both_tables_and_every_prior_output(self):
        common = ("--window", 64, "--fft", 128, "--hop", 21, "--start-sample", 13,
                  "--end-sample", 605, "--channel", "side", "--pair", "2,1",
                  "--min-hz", 1600, "--max-hz", 2480)
        flags = ("--onset-db", -45.5, "--onset-radius", 3)
        controls = ("--overlay-tracks", 2, "--refine", "--phase", "--prominence-db", 3,
                    "--peak-spacing-hz", 130, "--log-frequency", "--max-height", 8,
                    "--event-db", -46, "--mark-events", "--bands-per-octave", 6)
        pair = ("flux", "onsets")
        expected = self.export(pair, *common, *flags)
        expected.update(self.export(PEERS, *common, *controls))
        combined = self.export((*PEERS, *pair), *common, *controls, *flags)
        for name, data in expected.items():
            self.assertEqual(combined[name], data, name)

    def test_errors_and_aliases_preserve_existing_files(self):
        prior = self.root / "prior results.csv"
        prior.write_bytes(b"old result")
        for key, bad in (("--onset-db", (-241, 0.1, "nan", "inf", "1dB")),
                         ("--onset-radius", (-1, 4097, "1.5", "1e2", 1 << 64))):
            for value in bad:
                with self.subTest(option=key, value=value):
                    self.invoke("--inspect", key, value, code=2)
                    self.invoke("--force", "--onsets", prior, "--flux", "new", key, value, code=2)
            self.invoke("--onsets", "a", key, code=2)
            self.invoke("--onsets", "a", key, 0, key, 0, code=2)
            self.invoke("--flux", "a", "--events", "b", key, 0, code=2)
        for flag in ("--flux", "--onsets"):
            self.invoke(flag, code=2)
            self.invoke(flag, "", code=2)
            self.invoke(flag, "a", flag, "b", code=2)
            self.invoke("--inspect", flag, "a", code=2)
            self.invoke("--quiet", flag, prior, "--bands", "new", code=1)
            self.invoke("--force", flag, self.source, "--psd", prior, code=1)
            self.invoke("--force", flag, "missing/file", "--peaks", prior, code=1)
            self.invoke("--force", flag, "same", "--events", "./same", code=1)
        self.invoke("--force", "--flux", "same", "--onsets", "./same", code=1)
        self.invoke(*GRID, "--force", "--flux", prior, "--onsets", "ok", "--quiet")
        self.assertEqual(len(self.rows(prior.read_bytes())), 10)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
