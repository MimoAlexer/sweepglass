"""CLI isolation, selection and destination behavior for per-channel statistics."""

import csv
import json
import math
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
import wave


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
HEADER = ("channel,speaker,start_sample,end_sample_exclusive,samples,minimum,maximum,dc_offset,"
          "rms,rms_dbfs,ac_rms,peak,peak_dbfs,peak_sample,crest_db,zero_samples,"
          "negative_rail_samples,positive_rail_samples,longest_rail_run")
OTHERS = ("png", "plot", "peaks", "tracks", "events", "pitch", "features", "spectrum", "stereo", "psd")
BOUNDS = ("--start-sample", 7, "--end-sample", 333)
GRID = ("--fft", 64, "--hop", 23)


def samples(i):
    # With GRID and BOUNDS the last complete transform ends at sample 324
    # (exclusive). Each channel reaches its unique peak only in the tail.
    if i < 7 or i >= 333:
        return -2048, 2047
    if i >= 324:
        return (-2048 if i == 331 else 0), (2047 if i == 332 else 0)
    return (0, 1024, 0, -1024)[i % 4], (0, 0, 512, 0, 0, 0, -512, 0)[i % 8]


def stereo(mask=0x204, corrupt_tail=False):
    # Two 12-bit channels stored in 16-bit containers. Bits 2 and 9 identify
    # FC and SL. Indexing the source by the mask bit itself would be wrong.
    fmt = struct.pack("<HHIIHHHHI", 0xfffe, 2, 8192, 32768, 4, 16, 22, 12, mask)
    fmt += bytes.fromhex("01000000 0000 1000 8000 00aa00389b71")
    data = bytearray()
    for i in range(384):
        left, right = samples(i)
        low_bit = int(corrupt_tail and i == 330)
        data.extend(struct.pack("<hh", left << 4, (right << 4) | low_bit))
    body = b"WAVEfmt " + struct.pack("<I", len(fmt)) + fmt
    body += b"data" + struct.pack("<I", len(data)) + data
    return b"RIFF" + struct.pack("<I", len(body)) + body


class MeterCliTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="sweepglass meters ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "sound.wav"
        self.source.write_bytes(stereo())
        self.target = self.root / "channel levels.csv"

    def snapshot(self):
        return {p.name: (p.lstat().st_ino, p.lstat().st_mode,
                         os.readlink(p) if p.is_symlink() else p.read_bytes())
                for p in self.root.iterdir()}

    def invoke(self, *options, code=0, timeout=12):
        before = self.snapshot() if code else None
        cmd = [BINARY, self.source.name, *options]
        result = subprocess.run(list(map(str, cmd)), cwd=self.root, timeout=timeout,
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, code, f"{cmd!r}\n{result.stderr}")
        if code or "--quiet" in options:
            self.assertEqual(result.stdout, "")
        if code:
            self.assertEqual(self.snapshot(), before)
            self.assertIn("sweepglass:", result.stderr)
            self.assertNotIn(".sweepglass-", result.stderr)
            return result.stderr
        self.assertEqual(result.stderr, "")
        return result.stdout

    def rows(self):
        with self.target.open(newline="", encoding="ascii") as stream:
            table = csv.DictReader(stream)
            self.assertEqual(table.fieldnames, HEADER.split(","))
            rows = list(table)
        self.assertTrue(all(None not in row and None not in row.values() for row in rows))
        self.assertEqual([int(row["channel"]) for row in rows], list(range(1, len(rows) + 1)))
        return rows

    def test_standalone_header_summary_and_speaker_metadata(self):
        help_text = subprocess.check_output([BINARY, "--help"], text=True, timeout=10)
        self.assertIn("--channel-stats", help_text)
        for mask, speakers in ((0x204, ["FC", "SL"]), (0x80000004, ["FC", ""]), (0, ["", ""])):
            with self.subTest(mask=mask):
                self.source.write_bytes(stereo(mask))
                plan = json.loads(self.invoke("--inspect", "--channel", 2))
                self.assertEqual(plan["csv"]["channel_stats_rows"], 2)
                summary = self.invoke("--channel-stats", self.target.name)
                self.assertIn(self.target.name, summary)
                self.assertEqual([r["speaker"] for r in self.rows()], speakers)
                self.target.unlink()

    def test_inspection_and_rows_follow_source_channel_count(self):
        for count in (1, 3, 8):
            with self.subTest(channels=count):
                with wave.open(str(self.source), "wb") as stream:
                    stream.setnchannels(count)
                    stream.setsampwidth(2)
                    stream.setframerate(8192)
                    frame = b"".join(struct.pack("<h", 1024 * (i + 1)) for i in range(count))
                    stream.writeframes(frame * 384)
                args = (*GRID, *BOUNDS, "--channel", count)
                plan = json.loads(self.invoke("--inspect", *args))
                self.assertEqual(plan["csv"]["channel_stats_rows"], count)
                self.invoke(*args, "--channel-stats", self.target, "--features", "features.csv",
                            "--quiet", "--force")
                rows = self.rows()
                self.assertEqual([r["speaker"] for r in rows], [""] * count)
                self.assertEqual([float(r["dc_offset"]) for r in rows],
                                 [(i + 1) / 32 for i in range(count)])

    def test_overlap_and_ignored_tail_are_counted_once(self):
        settings = (*BOUNDS, *GRID, "--channel", "sL")
        plan = json.loads(self.invoke("--inspect", *settings))
        self.assertEqual(plan["stft"]["ignored_tail_samples"], 9)
        self.assertEqual(plan["csv"]["channel_stats_rows"], 2)
        self.invoke(*settings, "--features", "frames.csv", "--channel-stats", self.target, "--quiet")
        with (self.root / "frames.csv").open(newline="", encoding="ascii") as stream:
            frames = list(csv.DictReader(stream))
        self.assertEqual(int(frames[-1]["start_sample"]) + int(frames[-1]["valid_samples"]), 324)
        rows = self.rows()
        self.assertEqual(len(rows), 2)
        for index, row in enumerate(rows):
            values = [samples(i)[index] for i in range(7, 333)]
            self.assertEqual([int(row[key]) for key in ("start_sample", "end_sample_exclusive",
                                                        "samples", "peak_sample")],
                             [7, 333, len(values), 331 + index])
            self.assertEqual(int(row["zero_samples"]), values.count(0))
            self.assertEqual(int(row["positive_rail_samples"]), values.count(2047))
            self.assertEqual(int(row["negative_rail_samples"]), values.count(-2048))
            self.assertAlmostEqual(float(row["rms"]),
                                   math.sqrt(sum(x*x for x in values) / len(values)) / 2048,
                                   delta=1e-13)
        original = self.target.read_bytes()
        self.invoke(*BOUNDS, "--channel", "mix", "--fft", 16, "--hop", 1,
                    "--max-hz", 512, "--floor-db", -2, "--top", 1, "--quiet",
                    "--force", "--channel-stats", self.target)
        self.assertEqual(self.target.read_bytes(), original)

    def test_short_selection_excludes_fft_padding(self):
        self.invoke("--start-sample", 324, "--end-sample", 333, "--channel-stats", self.target,
                    "--channel", 1, "--peaks", "short.csv", "--quiet")
        rows = self.rows()
        self.assertEqual([int(r["samples"]) for r in rows], [9, 9])
        self.assertEqual([int(r["zero_samples"]) for r in rows], [8, 8])
        self.assertEqual([int(r["peak_sample"]) for r in rows], [331, 332])

    def test_pcm_padding_error_in_the_fft_tail_preserves_all_exports(self):
        self.source.write_bytes(stereo(corrupt_tail=True))
        self.target.write_bytes(b"prior channel summary")
        args = (*GRID, *BOUNDS, "--channel", "FC", "--quiet")
        self.invoke(*args, "--spectrum", "bins.csv")
        for peers in ((), ("--spectrum", "bins.csv", "--png", "new.png")):
            with self.subTest(peers=peers):
                error = self.invoke(*args, *peers, "--force", "--channel-stats", self.target, code=1)
                self.assertIn("330", error)
                self.assertIn("channel 2", error)
        self.invoke("--end-sample", 324, "--quiet", "--force", "--channel-stats", self.target)
        self.assertEqual([r["samples"] for r in self.rows()], ["324", "324"])

    def test_reject_usage_errors_and_protect_existing_destinations(self):
        self.target.write_bytes(b"prior table")
        for flags in (("--channel-stats",), ("--channel-stats", ""),
                      ("--channel-stats", "--quiet"), ("--inspect", "--channel-stats", "new"),
                      ("--channel-stats", "new", "--inspect"),
                      ("--channel-stats", "new", "--channel-stats", self.target)):
            with self.subTest(options=flags):
                self.invoke(*flags, code=2)
        for flags in (("--refine",), ("--track-gap", 1), ("--pitch-low", 500),
                      ("--event-min", 1), ("--max-width", 5), ("--channel", "FL")):
            with self.subTest(options=flags):
                self.invoke("--channel-stats", self.target, "--force", *flags, code=2)
        error = self.invoke("--png", "new.png", "--channel-stats", self.target, "--quiet", code=1)
        self.assertIn(self.target.name, error)
        self.invoke("--force", "--channel-stats", self.source, "--features", "new.csv", code=1)
        self.invoke("--force", "--peaks", self.target, "--channel-stats", "missing/out.csv", code=1)
        for name in OTHERS:
            with self.subTest(output=name):
                self.invoke("--force", "--channel-stats", "same", "--" + name, "./same", code=1)
        before = self.source.read_bytes()
        self.invoke("--force", "--channel-stats", self.target, "--quiet")
        self.assertEqual(len(self.rows()), 2)
        self.assertEqual(self.source.read_bytes(), before)

    def test_aliases_with_force(self):
        prior = self.root / "prior.csv"
        prior.write_bytes(b"prior spectrum")
        for kind, path in (("hard", self.source), ("hard", prior),
                           ("symbolic", self.source), ("symbolic", self.root / "missing")):
            with self.subTest(kind=kind, path=path.name):
                try:
                    if kind == "hard":
                        os.link(path, self.target)
                    else:
                        self.target.symlink_to(path.name)
                except (OSError, NotImplementedError) as error:
                    self.skipTest(f"{kind} links unavailable: {error}")
                self.invoke("--channel-stats", self.target, "--spectrum", prior, "--force", code=1)
                self.target.unlink()

    def test_combined_run_preserves_all_previous_formats(self):
        self.invoke(*BOUNDS, "--channel-stats", self.target, "--quiet")
        expected = self.target.read_bytes()
        self.target.unlink()
        paths = {name: self.root / ("out." + name) for name in OTHERS}
        targets = [x for name, path in paths.items() for x in ("--" + name, path)]
        args = (*GRID, *BOUNDS, *targets, "--quiet", "--channel", "SL",
                "--min-hz", 256, "--max-hz", 3584, "--event-db", -40, "--event-gap", 1,
                "--top", 3, "--refine", "--overlay-tracks", 1, "--track-gap", 1,
                "--log-frequency", "--max-width", 5, "--max-height", 10)
        self.invoke(*args)
        original = {name: path.read_bytes() for name, path in paths.items()}
        for path in paths.values():
            path.unlink()
        self.invoke("--channel-stats", self.target, *args)
        self.assertEqual(self.target.read_bytes(), expected)
        for name, path in paths.items():
            self.assertEqual(path.read_bytes(), original[name], name)
        self.assertEqual(set(self.root.iterdir()), {self.source, self.target, *paths.values()})

    def test_stats_only_avoids_unrequested_transforms(self):
        # Under 400 KiB of PCM, but 34,465 large FFTs if the meter-only path
        # accidentally processes the STFT grid. The timeout is a guard, not a
        # performance target. There are no large exports in this check.
        with wave.open(str(self.source), "wb") as stream:
            stream.setnchannels(2)
            stream.setsampwidth(2)
            stream.setframerate(48000)
            stream.writeframes(struct.pack("<hh", 16384, -8192) * 100000)
        args = ("--fft", 65536, "--hop", 1)
        plan = json.loads(self.invoke("--inspect", *args))
        self.assertEqual(plan["stft"]["frames"], 34465)
        self.assertFalse(plan["image"]["fits_limits"])
        self.invoke(*args, "--quiet", "--channel-stats", self.target, timeout=8)
        rows = self.rows()
        self.assertEqual([r["samples"] for r in rows], ["100000", "100000"])
        self.assertEqual([r["speaker"] for r in rows], ["", ""])
        self.assertEqual([float(r["rms"]) for r in rows], [.5, .25])


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
