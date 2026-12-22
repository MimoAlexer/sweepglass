"""CLI compatibility, ranking and track routing for optional peak filters."""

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
import xml.etree.ElementTree as ET


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
BASE = "frame,start_sample,time_s,bin,frequency_hz,amplitude,dbfs,rank".split(",")
FIT = ["estimated_hz", "estimated_amplitude", "estimated_dbfs"]
PHASE = ["phase_rad", "instant_hz"]
TRACKS = BASE + "track_id,point,gap,track_hz,track_amplitude,source".split(",")
PEERS = ("png", "plot", "features", "spectrum", "psd", "bands", "pitch", "events",
         "labels", "stereo", "coherence", "channel-stats", "audio", "band-audio",
         "waveform", "envelope", "delay", "aligned-audio")
RATE, SIZE, HOP, FRAMES = 8192, 128, 64, 9
GRID = ("--fft", SIZE, "--hop", HOP, "--channel", 1, "--floor-db", -45)
PROM = "--prominence-db"
SPACE = "--peak-spacing-hz"


class PeakFiltersCliTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="sweepglass peak filters ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / "three tones.wav"
        # The second strongest tone is 192 Hz above the strongest one.
        # Excluding it lets the more distant third tone enter a top-two list.
        pcm = bytearray()
        for i in range(SIZE + HOP * (FRAMES - 1)):
            angle = math.tau * i / SIZE
            left = sum(level * math.cos(k * angle) for k, level in ((10, .48), (13, .24), (36, .12)))
            right = .2 * math.sin(8 * angle)
            pcm.extend(struct.pack("<hh", round(32768 * left), round(32768 * right)))
        with wave.open(str(self.source), "wb") as stream:
            stream.setnchannels(2)
            stream.setsampwidth(2)
            stream.setframerate(RATE)
            stream.writeframes(pcm)

    def snapshot(self):
        return {p.name: (p.stat().st_ino, p.stat().st_mtime_ns, p.read_bytes())
                for p in self.root.iterdir()}

    def invoke(self, *args, code=0):
        before = self.snapshot() if code else None
        quiet = () if "--inspect" in args else ("--quiet",)
        command = [BINARY, self.source, *GRID, *quiet, *args]
        p = subprocess.run(list(map(str, command)), cwd=self.root, timeout=12,
                           text=True, capture_output=True)
        self.assertEqual(p.returncode, code, f"{command!r}\n{p.stderr}")
        self.assertEqual(p.stdout, "")
        if code:
            self.assertEqual(self.snapshot(), before)
            self.assertIn("sweepglass:", p.stderr)
            self.assertNotIn(".sweepglass-", p.stderr)
        else:
            self.assertEqual(p.stderr, "")

    def export(self, formats, *args):
        with tempfile.TemporaryDirectory(dir=self.root) as temp:
            paths = {name: Path(temp) / name for name in formats}
            outputs = [item for name, path in paths.items() for item in ("--" + name, path)]
            self.invoke(*args, *outputs)
            self.assertEqual(set(Path(temp).iterdir()), set(paths.values()))
            return {name: path.read_bytes() for name, path in paths.items()}

    def read(self, data, columns):
        reader = csv.DictReader(io.StringIO(data.decode("ascii")))
        self.assertEqual(reader.fieldnames, columns)
        rows = list(reader)
        self.assertTrue(all(None not in row and None not in row.values() for row in rows))
        return rows

    def check_tracks(self, output, columns, overlay=True):
        peaks = self.read(output["peaks"], columns)
        tracks = self.read(output["tracks"], TRACKS)
        self.assertEqual([{k: r[k] for k in BASE} for r in tracks],
                         [{k: r[k] for k in BASE} for r in peaks])
        if "plot" in output:
            document = ET.fromstring(output["plot"])
            paths = document.findall(".//{*}path[@data-track-id]")
            traces = {node.get("data-track-id"): int(node.get("data-hits")) for node in paths}
            hits = {}
            for row in tracks:
                key = row["track_id"]
                hits[key] = hits.get(key, 0) + 1
            expected = {key: n for key, n in hits.items() if n >= 3} if overlay else {}
            self.assertEqual(traces, expected)
        return peaks

    def test_default_columns_and_explicit_zero_filters(self):
        topic = subprocess.check_output([BINARY, "--help", "tones"], text=True, timeout=10)
        self.assertIn(PROM, topic)
        self.assertIn(SPACE, topic)
        formats = ("peaks", "tracks", "plot")
        for refine in (False, True):
            for phase in (False, True):
                with self.subTest(refine=refine, phase=phase):
                    flags = ("--overlay-tracks", 3)
                    flags += ("--phase",) if phase else ()
                    flags += ("--refine",) if refine else ()
                    columns = BASE + (FIT if refine else []) + (PHASE if phase else [])
                    normal = self.export(formats, *flags)
                    rows = self.check_tracks(normal, columns)
                    self.assertEqual(len(rows), 3 * FRAMES)
                    self.assertEqual(self.export(formats, *flags, SPACE, 0), normal)
                    extra = self.export(formats, PROM, 0, *flags, SPACE, 0)
                    measured = self.check_tracks(extra, columns + ["prominence_db"])
                    self.assertEqual([{k: row[k] for k in columns} for row in measured], rows)
                    self.assertTrue(all(float(row["prominence_db"]) >= 0 for row in measured))
                    for name in ("tracks", "plot"):
                        self.assertEqual(extra[name], normal[name])

    def test_spacing_boundary_precedes_top_and_routes_to_every_tracker(self):
        formats = ("peaks", "tracks", "plot")
        for spacing, bins in ((192, (10, 13)), (192.125, (10, 36)), (RATE // 2, (10,))):
            with self.subTest(spacing=spacing):
                options = (SPACE, spacing, "--top", 2)
                overlay = ("--overlay-tracks", 3)
                together = self.export(formats, *options, *overlay)
                peaks = self.check_tracks(together, BASE)
                expected = [(frame, i, k) for frame in range(FRAMES)
                            for i, k in enumerate(bins, start=1)]
                self.assertEqual([(int(r["frame"]), int(r["rank"]), int(r["bin"])) for r in peaks],
                                 expected)
                for name in formats:
                    extra = overlay if name == "plot" else ()
                    alone = self.export((name,), *options, *extra)
                    self.assertEqual(alone[name], together[name], name)

    def test_prominence_filter_applies_without_needing_a_peaks_csv(self):
        columns = BASE + ["prominence_db"]
        original = self.read(self.export(("peaks",), PROM, 0)["peaks"], columns)
        self.assertEqual(len(original), 3 * FRAMES)
        for minimum in (12, 240):
            with self.subTest(minimum=minimum):
                # Reuse the measured prominence for routing checks, independently
                # of how a peak's contour is estimated from the spectrum.
                expected = []
                for frame in range(FRAMES):
                    keep = [row for row in original if int(row["frame"]) == frame
                            and float(row["prominence_db"]) >= minimum]
                    expected.extend(dict(row, rank=str(i)) for i, row in enumerate(keep, start=1))
                self.assertLess(len(expected), len(original))
                flags = (PROM, minimum)
                overlay = ("--overlay-tracks", 3)
                together = self.export(("peaks", "tracks", "plot"), *flags, *overlay)
                self.assertEqual(self.check_tracks(together, columns), expected)
                self.assertEqual(self.export(("tracks",), *flags)["tracks"], together["tracks"])
                self.assertEqual(self.export(("plot",), *flags, *overlay)["plot"], together["plot"])

    def test_unrelated_outputs_and_retained_measurements_do_not_change(self):
        formats = (*PEERS, "peaks", "tracks")
        common = ("--phase", "--refine", "--top", 3, "--bands-per-octave", 6,
                  "--pair", "2,1", "--lag-samples", 3, "--max-lag", 12, "--event-db", -40,
                  "--mark-events", "--log-frequency", "--max-width", 5, "--max-height", 7,
                  "--columns", 31, "--band-gain-db", -3)
        old = self.export(formats, *common)
        new = self.export(formats, *common, SPACE, 192.125, PROM, 1)
        for name in PEERS:
            self.assertEqual(new[name], old[name], name)
        fields = BASE + FIT + PHASE
        original = self.read(old["peaks"], fields)
        retained = self.read(new["peaks"], fields + ["prominence_db"])
        self.assertTrue(retained)
        self.assertLess(len(retained), len(original))
        lookup = {(row["frame"], row["bin"]): row for row in original}
        for row in retained:
            prior = lookup[row["frame"], row["bin"]]
            for key in fields:
                if key != "rank":
                    self.assertEqual(row[key], prior[key], key)
        # --mark-events alone should never draw track paths.
        self.check_tracks(new, fields + ["prominence_db"], overlay=False)
        drawn = self.export(formats, *common, SPACE, 192.125, PROM, 1, "--overlay-tracks", 3)
        self.check_tracks(drawn, fields + ["prominence_db"])
        self.assertNotEqual(new["plot"], drawn["plot"])
        self.assertEqual(new["tracks"], drawn["tracks"])

    def test_bounds_and_dependency_errors_preserve_prior_outputs(self):
        old = self.root / "prior peaks.csv"
        old.write_bytes(b"previous run")
        for flag, upper in ((PROM, 240), (SPACE, RATE / 2)):
            for args in (("--inspect",), ("--spectrum", "s", "--phase"), ("--plot", "p"),
                         ("--png", "p"), ("--events", "e"), ("--pitch", "q")):
                with self.subTest(flag=flag, unrelated=args):
                    self.invoke(*args, flag, 0, code=2)
            for bad in (-0.01, upper + .01, "nan", "inf", "1Hz", ""):
                with self.subTest(flag=flag, invalid=bad):
                    self.invoke("--force", "--peaks", old, "--tracks", "new.csv", flag, bad, code=2)
            self.invoke("--peaks", "p", flag, code=2)
            self.invoke("--tracks", "t", flag, 1, flag, 2, code=2)
            self.invoke("--overlay-tracks", 2, flag, 1, code=2)
        options = (PROM, 3, SPACE, 250, "--tracks", "new.csv")
        self.invoke(*options, "--peaks", old, code=1)
        self.invoke(*options, "--force", "--peaks", self.source, code=1)
        self.invoke(*options, "--force", "--peaks", "./new.csv", code=1)
        self.invoke(*options, "--force", "--peaks", old, "--plot", "missing/plot.svg",
                    "--overlay-tracks", 3, code=1)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
