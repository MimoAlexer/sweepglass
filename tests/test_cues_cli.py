"""Cue chunk validation, optional metadata access and crop routing at the CLI."""

import csv
import io
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
HEADER = "cue_id,sample,time_s,selection_sample,selection_time_s,position".split(",")
LIMIT = (1 << 32) - 1
COUNT = 512
GRID = ("--fft", 128, "--hop", 43, "--channel", 1)
CROP = ("--start-cue", 0, "--end-cue", LIMIT)
PEERS = ("png", "plot", "peaks", "tracks", "features", "spectrum", "psd", "pitch",
         "events", "labels", "stereo", "coherence", "channel-stats", "audio", "band-audio",
         "waveform", "envelope", "delay", "aligned-audio", "bands", "band-plot", "flux",
         "onsets", "onset-labels", "harmonics", "notes", "note-labels", "midi")


def chunk(tag, payload):
    return struct.pack("<4sI", tag, len(payload)) + payload + b"\0" * (len(payload) % 2)


def point(key, sample, tag=b"data", start=0, block=0):
    return struct.pack("<II4sIII", key, 37, tag, start, block, sample)


def markers(*points):
    return chunk(b"cue ", struct.pack("<I", len(points)) + b"".join(points))


VALID = markers(point(7, 0), point(0, 16), point(3, 256), point(42, 256),
                point(LIMIT, 480), point(8, COUNT))


def recording(metadata=VALID, bad_padding=False):
    # Extensible PCM carries twelve significant bits in a sixteen-bit word.
    fmt = struct.pack("<HHIIHHHHI", 0xfffe, 2, 8192, 32768, 4, 16, 22, 12, 3)
    fmt += bytes.fromhex("01000000 0000 1000 8000 00aa00389b71")
    pcm = b"".join(struct.pack("<hh", (0, 16000, 0, -16000)[i % 4], int(bad_padding and i == 40))
                   for i in range(COUNT))
    body = b"WAVE" + chunk(b"fmt ", fmt) + chunk(b"JUNK", b"abc") + chunk(b"data", pcm) + metadata
    return struct.pack("<4sI", b"RIFF", len(body)) + body


class CuesCliTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="sg markers ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "field recording.wav"
        self.source.write_bytes(recording())
        self.table = self.root / "locations.csv"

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
            return p.stderr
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

    def test_help_summary_and_closed_crop(self):
        help_text = subprocess.check_output([BINARY, "--help"], text=True, timeout=10)
        for name in ("--cues", "--start-cue", "--end-cue"):
            self.assertIn(name, help_text)
        for bounds, start, end, ids in (
            ((), 0, 512, {7, 0, 3, 42, LIMIT, 8}),
            (("--start-cue", 0), 16, 512, {0, 3, 42, LIMIT, 8}),
            (("--end-cue", LIMIT), 0, 480, {7, 0, 3, 42, LIMIT}),
            (CROP, 16, 480, {0, 3, 42, LIMIT}),
            (("--start-sample", 481), 481, 512, {8}),
        ):
            with self.subTest(bounds=bounds):
                plan = json.loads(self.invoke("--inspect", *bounds))
                self.assertEqual(plan["input"]["cue_count"], 6)
                self.assertEqual(plan["csv"]["cue_rows"], len(ids))
                self.assertEqual(plan["selection"]["start_sample"], start)
                self.assertEqual(plan["selection"]["end_sample_exclusive"], end)
                summary = self.invoke(*bounds, "--cues", self.table, "--force")
                unit = "cue" if len(ids) == 1 else "cues"
                self.assertIn(f"{len(ids)} {unit} ", summary)
                self.assertIn(self.table.name, summary)
                rows = self.rows(self.table.read_bytes())
                self.assertEqual(len(rows), len(ids))
                self.assertEqual({int(row["cue_id"]) for row in rows}, ids)

    def test_no_markers_and_empty_chunk_still_write_a_header(self):
        for metadata in (b"", markers()):
            self.source.write_bytes(recording(metadata))
            plan = json.loads(self.invoke("--inspect"))
            self.assertEqual((plan["input"]["cue_count"], plan["csv"]["cue_rows"]), (0, 0))
            self.assertIn("0 cues", self.invoke("--cues", self.table, "--force"))
            self.assertEqual(self.rows(self.table.read_bytes()), [])
            self.invoke("--start-cue", 0, "--cues", self.table, "--force", code=2)

    def test_only_pcm_consumers_decode_reduced_precision_samples(self):
        self.source.write_bytes(recording(bad_padding=True))
        self.assertEqual(json.loads(self.invoke("--inspect", *CROP))["csv"]["cue_rows"], 4)
        self.invoke("--cues", self.table, *CROP, "--quiet")
        self.assertEqual(len(self.rows(self.table.read_bytes())), 4)
        self.invoke("--audio", "bad.wav", *CROP, "--cues", self.table, "--force", code=1)

    def test_malformed_metadata_is_opt_in_and_never_partially_published(self):
        expected = self.export(("audio", "features"), *GRID)
        self.table.write_bytes(b"prior result")
        malformed = (
            chunk(b"cue ", b""), chunk(b"cue ", b"\x00" * 3),
            chunk(b"cue ", struct.pack("<I", 1)), chunk(b"cue ", struct.pack("<I", LIMIT)),
            chunk(b"cue ", struct.pack("<I", 1) + point(0, 1) + b"x"),
            markers() + VALID, VALID + markers(), markers(point(7, 2), point(7, 3)),
            markers(point(0, 1, tag=b"slnt")), markers(point(0, 1, start=1)),
            markers(point(0, 1, block=1)), markers(point(0, COUNT + 1)),
        )
        for index, payload in enumerate(malformed):
            with self.subTest(case=index):
                self.source.write_bytes(recording(payload))
                self.assertEqual(self.export(("audio", "features"), *GRID), expected)
                for args in (("--inspect",), ("--cues", self.table, "--force", "--audio", "new"),
                             ("--start-cue", 0, "--features", self.table, "--force", "--quiet")):
                    self.assertIn("cue", self.invoke(*args, code=1).lower())

    def test_metadata_limit_counts_records_not_bytes_or_distinct_offsets(self):
        data = b"".join(point(i, i % COUNT) for i in range(65536))
        self.source.write_bytes(recording(chunk(b"cue ", struct.pack("<I", 65536) + data)))
        plan = json.loads(self.invoke("--inspect"))
        self.assertEqual((plan["input"]["cue_count"], plan["csv"]["cue_rows"]), (65536, 65536))
        oversized = chunk(b"cue ", struct.pack("<I", 65537) + data + point(65536, COUNT))
        self.source.write_bytes(recording(oversized))
        self.assertIn("cue", self.invoke("--inspect", code=1).lower())
        self.invoke("--audio", "plain.wav", "--quiet")

    def test_cue_bounds_and_sample_bounds_give_the_same_exports(self):
        samples = ("--start-sample", 16, "--end-sample", 480)
        controls = (*GRID, "--fundamental-hz", 512, "--mark-events", "--mark-onsets",
                    "--overlay-tracks", 2, "--refine", "--phase", "--log-frequency")
        baseline = self.export(PEERS, *samples, *controls)
        baseline.update(self.export(("cues",), *samples))
        combined = self.export((*PEERS, "cues"), *CROP, *controls)
        for name, data in baseline.items():
            self.assertEqual(combined[name], data, name)
        self.assertEqual(self.export(("audio",), *GRID, *CROP)["audio"], baseline["audio"])

    def test_usage_errors_unknown_ids_and_empty_ranges(self):
        self.table.write_bytes(b"previous result")
        for args in (("--cues",), ("--cues", ""), ("--cues", "a", "--cues", "b"),
                     ("--inspect", "--cues", "a"), ("--inspect", "--start-cue"),
                     ("--inspect", "--end-cue"), ("--inspect", "--end-cue", 3, "--end-cue", 8)):
            self.invoke(*args, code=2)
        for key, valid in (("--start-cue", 0), ("--end-cue", LIMIT)):
            for value in (-1, LIMIT + 1, "3.5", "1e1", 99):
                self.invoke("--inspect", key, value, code=2)
            for bound, value in (("--start-s", 0), ("--end-s", ".05"),
                                 ("--start-sample", 0), ("--end-sample", COUNT)):
                self.invoke("--inspect", key, valid, bound, value, code=2)
        for bounds in (("--start-cue", 99), ("--end-cue", 99), ("--start-cue", 8),
                       ("--end-cue", 7), ("--start-cue", 3, "--end-cue", 42),
                       ("--start-cue", LIMIT, "--end-cue", 0)):
            with self.subTest(bounds=bounds):
                self.invoke(*bounds, "--force", "--quiet", "--audio", self.table, code=2)

    def test_conflicts_do_not_overwrite_input_or_preexisting_outputs(self):
        self.table.write_bytes(b"previous table")
        self.invoke("--cues", self.table, "--plot", "new", code=1)
        self.invoke("--cues", self.source, "--audio", self.table, "--force", code=1)
        self.invoke("--cues", "missing/file", "--psd", self.table, "--force", code=1)
        for name in ("audio", "events", "note-labels", "png", "midi", "features"):
            self.invoke("--force", "--cues", "same", "--" + name, "./same", code=1)
        self.source.write_bytes(recording(markers(point(0, COUNT + 1))))
        # A failed metadata preflight with --force must leave both files intact.
        self.invoke("--force", "--cues", self.table, "--midi", "new.mid", "--quiet", code=1)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
