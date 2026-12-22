"""Reopen normalized WAVs and compare their measurements, routes and markers."""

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


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
WAV = "normalized-audio"
FLAG = "--" + WAV
TARGET = ("--target-lufs", -23, "--ceiling-dbtp", -3)
RATE, START, COUNT = 8003, 17, 24026
CUES = ((9, START - 1), (17, START), (99, START + RATE + 9), (102, START + COUNT))
PEERS = ("loudness", "loudness-history", "loudness-plot", "true-peaks", "channel-stats",
         "audio", "float-audio", "aligned-audio", "band-audio", "residual-audio", "pair-audio",
         "difference-audio", "compare", "compare-frames", "compare-summary", "error-ranges",
         "error-labels", "cues", "png", "plot", "waveform", "features", "noise-profile")


def recording(lfe_only=False, bad_tail=False):
    # The loudest stored channel is LFE. FL and FR have opposite polarity
    # and a 2:1 amplitude ratio, so their mid signal is one quarter of FL.
    width = 4 if bad_tail else 2
    stride = 6 * width
    fmt = struct.pack("<HHIIHHHHII", 0xfffe, 6, RATE, RATE * stride, stride, 8 * width,
                      22, 8 * width, 0x60f, 3 if bad_tail else 1)
    fmt += bytes.fromhex("0000 1000 8000 00aa00389b71")
    pack = struct.Struct("<6f" if bad_tail else "<6h").pack
    block = bytearray()
    for i, step in enumerate((0, 1, 2, 1, 0, -1, -2, -1)):
        k = 0 if lfe_only else step
        values = (1600 * k, -800 * k, 0, 30000 if i % 4 < 2 else -30000, 200 * k, 0)
        block.extend(pack(*(v / 32768 for v in values)) if bad_tail else pack(*values))
    data = bytearray(START * stride) + (block * (COUNT // 8 + 1))[:COUNT * stride]
    if bad_tail:
        struct.pack_into("<f", data, len(data) - stride + 3 * width, float("nan"))
    body = b"WAVEfmt " + struct.pack("<I", len(fmt)) + fmt + struct.pack("<4sI", b"data", len(data)) + data
    points = b"".join(struct.pack("<II4sIII", key, n, b"data", 0, 0, n) for key, n in CUES)
    body += struct.pack("<4sII", b"cue ", len(points) + 4, len(CUES)) + points
    return b"RIFF" + struct.pack("<I", len(body)) + body


class NormalizedCliTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="private_render_L77 ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "studio D08.wav"
        self.source.write_bytes(recording())
        self.crop = ("--start-sample", START)

    def snapshot(self):
        return {p.name: (p.stat().st_ino, p.stat().st_mtime_ns, p.read_bytes())
                for p in self.root.iterdir()}

    def invoke(self, *args, code=0, source=None):
        before = self.snapshot() if code in (1, 2) else None
        cmd = [str(item) for item in (BINARY, source or self.source, *args)]
        result = subprocess.run(cmd, cwd=self.root, capture_output=True, timeout=20)
        self.assertEqual(result.returncode, code, f"{cmd!r}\n{result.stderr}")
        if before is not None:
            self.assertEqual(self.snapshot(), before)
            self.assertEqual(result.stdout, b"")
            self.assertIn(b"sweepglass:", result.stderr)
            return result.stderr.decode()
        self.assertEqual(result.stderr, b"")
        if "--quiet" in args:
            self.assertEqual(result.stdout, b"")
        return result.stdout

    def export(self, names, *args, code=0):
        with tempfile.TemporaryDirectory(dir=self.root) as folder:
            paths = {name: Path(folder) / name for name in names}
            flags = [token for key, path in paths.items() for token in ("--" + key, path)]
            stdout = self.invoke(*args, *flags, code=code)
            self.assertEqual(set(Path(folder).iterdir()), set(paths.values()))
            return stdout, {name: path.read_bytes() for name, path in paths.items()}

    def reopen(self, path, *args):
        return self.invoke("--allow-float", *args, source=path)

    def marks(self, path):
        output = self.root / "points.csv"
        self.reopen(path, "--cues", output, "--force", "--quiet")
        return [(int(row["cue_id"]), int(row["sample"]))
                for row in csv.DictReader(output.read_text().splitlines())]

    def test_standalone_binary64_reopens_and_post_measurement_matches(self):
        for mode, route, channels, mask in (("signal", ("--channel", "FL"), 1, 0),
                                            ("pair", ("--pair", "SR,FL"), 2, 0),
                                            ("program", ("--channel", "FC"), 6, 0x60f)):
            with self.subTest(mode=mode):
                args = (*self.crop, *TARGET, "--loudness-mode", mode, *route, "--copy-cues")
                path = self.root / (mode + ".wav")
                self.assertIn(path.name.encode(), self.invoke(*args, FLAG, path))
                _, files = self.export((WAV, "loudness"), *args, "--quiet")
                self.assertEqual(path.read_bytes(), files[WAV])
                original = json.loads(files["loudness"])
                after = original["normalized_audio"]
                self.assertEqual((after["channels"], after["channel_mask"]), (channels, mask))
                info = json.loads(self.reopen(path, "--inspect"))["input"]
                self.assertEqual((info["channels"], info["channel_mask"]), (channels, mask))
                self.assertEqual((info["bits_per_sample"], info["encoding"]), (64, "ieee_float"))
                self.assertEqual((info["sample_rate_hz"], info["samples_per_channel"]), (RATE, COUNT))
                self.assertEqual(self.marks(path), [(17, 0), (99, RATE + 9), (102, COUNT)])
                report, levels = self.root / "readback.json", self.root / "readback.csv"
                self.reopen(path, "--loudness-mode", mode, "--loudness", report,
                            "--true-peaks", levels, "--force", "--quiet")
                measured = json.loads(report.read_bytes())
                self.assertNotIn("normalized_audio", measured)
                peaks = list(csv.DictReader(levels.read_text().splitlines()))
                if mode == "pair":
                    self.assertEqual(float(peaks[0]["sample_peak"]), 0)  # Silent SR on the left.
                    self.assertGreater(float(peaks[1]["sample_peak"]), 0)
                peak = max(float(p["true_peak_dbtp"]) for p in peaks)
                self.assertAlmostEqual(after["true_peak_dbtp"], peak, places=8)
                self.assertAlmostEqual(after["integrated_lufs"], measured["integrated_lufs"], places=8)
                self.assertLessEqual(peak, -3 + 1e-8)
                self.assertAlmostEqual(measured["integrated_lufs"],
                                       original["gain_plan"]["estimated_lufs"], places=7)

    def test_no_implicit_render_and_standalone_embedded_event(self):
        default = json.loads(self.invoke(*self.crop, "--inspect"))
        plan = json.loads(self.invoke(*self.crop, "--inspect", *TARGET))
        self.assertEqual(plan["loudness"].pop("target_lufs"), -23)
        self.assertEqual(plan["loudness"].pop("ceiling_dbtp"), -3)
        self.assertEqual(default, plan)
        self.assertEqual(set(self.root.iterdir()), {self.source})
        path = self.root / "events.wav"
        args = (*self.crop, *TARGET, "--channel", "FL", "--fft", 256, "--hop", 128, FLAG, path)
        self.invoke(*args, "--quiet")
        self.assertEqual(self.marks(path), [])
        self.invoke(*args, "--embed-cues", "events", "--event-db", -60, "--force", "--quiet")
        self.assertEqual(self.marks(path), [(1, 0)])

    def test_status_three_publishes_normalized_and_existing_outputs_with_markers(self):
        reference = self.root / "reference.wav"
        reference.write_bytes(recording())
        args = (*self.crop, *TARGET, "--channel", "FL", "--pair", "SR,FL", "--summary",
                "--loudness-mode", "program", "--loudness-range", "--noise-range", "0:1024",
                "--reference", reference, "--reference-channel", "FC", "--check-error", .001,
                "--error-gap", 2, "--embed-cues", "error-peaks", "--mark-errors", "--mark-cues",
                "--fft", 1024, "--hop", 512, "--max-width", 4, "--max-height", 8,
                "--min-hz", 875, "--max-hz", 1125, "--columns", 16)
        before, plain = self.export(PEERS, *args, code=3)
        after, combined = self.export((*PEERS, WAV), *args, code=3)
        self.assertEqual(before, after)
        report = json.loads(combined.pop("loudness"))
        post = report.pop("normalized_audio")
        self.assertEqual(report, json.loads(plain.pop("loudness")))
        self.assertTrue(math.isfinite(post["integrated_lufs"]))
        for name, data in plain.items():
            self.assertEqual(data, combined[name], name)
        path = self.root / "result.wav"
        path.write_bytes(combined[WAV])
        self.assertEqual(self.marks(path), [(1, 2)])

    def test_invalid_controls_and_source_or_destination_aliases(self):
        self.assertIn(FLAG, subprocess.check_output([BINARY, "--help"], text=True, timeout=10))
        old = self.root / "previous.wav"
        old.write_bytes(b"keep audio")
        for flags in ((), ("",), ("out", FLAG, "two"), ("out", "--inspect"),
                      ("out", "--loudness-range"), ("out", "--copy-cues", "--embed-cues", "events")):
            self.invoke(*TARGET, FLAG, *flags, code=2)
        self.invoke(FLAG, old, "--force", "--loudness", "new", code=2)
        args = (*self.crop, *TARGET, "--channel", "FL", "--summary", FLAG)
        self.invoke(*args, old, "--loudness", "new", code=1)
        self.invoke(*args, self.source, "--force", code=1)
        for key in ("--audio", "--loudness", "--float-audio", "--true-peaks"):
            self.invoke(*args, old, key, "./previous.wav", "--force", code=1)
        other = self.root / "second.wav"
        other.write_bytes(recording())
        self.invoke(*args, other, "--reference", other, "--check-error", 0, "--force", code=1)
        self.invoke(*args, other, "--noise-file", other, "--noise-profile", "profile", "--force", code=1)
        try:
            os.link(self.source, self.root / "linked")
        except (OSError, NotImplementedError) as error:
            self.skipTest(f"hard links unavailable: {error}")
        self.invoke(*args, "linked", "--force", code=1)

    def test_unrenderable_or_invalid_audio_leaves_the_whole_output_set_intact(self):
        old = self.root / "old.wav"
        old.write_bytes(b"previous render")
        (self.root / "frames").write_bytes(b"previous analysis")
        render = (*self.crop, *TARGET, FLAG, old, "--force", "--summary", "--loudness", "report",
                  "--features", "frames", "--loudness-history", "ticks", "--audio", "new.wav")
        for opts in (("--channel", "FC"), ("--channel", "FL", "--end-sample", START + 10),
                     ("--loudness-mode", "pair", "--pair", "FC,SR")):
            self.invoke(*render, *opts, code=2)
        self.source.write_bytes(recording(lfe_only=True))
        self.invoke(*render, "--loudness-mode", "program", code=2)
        self.source.write_bytes(recording(bad_tail=True))
        problem = self.invoke(*render, "--loudness-mode", "program", "--allow-float", code=1)
        self.assertIn(f"sample {START + COUNT - 1}", problem)
        self.assertIn("channel 4", problem)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
