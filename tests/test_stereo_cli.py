"""Integration checks for stereo planning, channel labels and CLI option scope."""

import csv
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
import wave
import xml.etree.ElementTree as ET


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"


class StereoCliTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="sweepglass stereo cli ")
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.source = self.work / "source recording.wav"
        self.target = self.work / "stereo.csv"

    def write(self, channels):
        with wave.open(str(self.source), "wb") as out:
            out.setnchannels(channels)
            out.setsampwidth(1)
            out.setframerate(8000)
            out.writeframes(bytes((i * 17 + i // 9) % 256 for i in range(384 * channels)))

    def invoke(self, *args, code=0):
        result = subprocess.run([BINARY, self.source, "--fft", "64", "--hop", "13", *args],
                                cwd=self.work, capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, code, f"{result.args!r}\n{result.stderr}")
        self.assertEqual(bool(result.stderr), bool(code), result.stderr)
        if code or "--quiet" in args:
            self.assertEqual(result.stdout, "")
        return result.stdout

    def unchanged(self, *args):
        def files():
            return {p.name: (p.stat().st_ino, p.read_bytes()) for p in self.work.iterdir()}

        before = files()
        self.invoke(*args, code=2)
        self.assertEqual(files(), before)

    def test_inspect_null_without_a_pair_and_preserve_existing_exports(self):
        self.target.write_bytes(b"previous result")
        for count in (1, 3, 8):
            self.write(count)
            with self.subTest(channels=count):
                for channel in ("mix", str(count)):
                    plan = json.loads(self.invoke("--inspect", "--channel", channel))
                    self.assertEqual(plan["selection"]["channel"], channel)
                    self.assertIsNone(plan["csv"]["stereo_rows"])
                self.unchanged("--force", "--stereo", self.target, "--features", "new.csv")
                for channel in ("mid", "side"):
                    self.unchanged("--channel", channel, "--inspect")
                    self.unchanged("--channel", channel, "--force", "--features", self.target)

    def test_pair_plan_matches_clipped_and_padded_exports(self):
        self.write(2)
        for channel, stop, valid, starts in (("mid", ".0245", 64, range(4, 133, 13)),
                                             ("side", ".0015", 8, [4])):
            with self.subTest(channel=channel):
                args = ("--channel", channel, "--start-s", ".0005", "--end-s", stop,
                        "--max-width", "3", "--max-height", "11", "--log-frequency")
                plan = json.loads(self.invoke("--inspect", *args))
                self.assertEqual(plan["selection"]["channel"], channel)
                self.assertEqual(plan["csv"]["stereo_rows"], len(starts))
                summary = self.invoke(*args, "--force", "--stereo", self.target,
                                      "--png", "view.png", "--plot", "view.svg")
                self.assertIn(f"{len(starts)} stereo row", summary)
                with self.target.open(newline="", encoding="ascii") as f:
                    rows = list(csv.DictReader(f))
                self.assertEqual([int(r["start_sample"]) for r in rows], list(starts))
                self.assertEqual([int(r["valid_samples"]) for r in rows], [valid] * len(starts))
                for end, row in (("first", rows[0]), ("last", rows[-1])):
                    self.assertAlmostEqual(float(row["time_s"]), plan["stft"][end + "_center_s"])
                png = (self.work / "view.png").read_bytes()
                self.assertEqual(struct.unpack_from(">II", png, 16),
                                 (plan["image"]["width"], plan["image"]["height"]))
                self.assertIn(f"channel {channel}".encode("ascii"), png)
                svg = ET.parse(self.work / "view.svg")
                self.assertIn(f"channel {channel}", " ".join(svg.getroot().itertext()))

    def test_mid_and_side_exports_do_not_depend_on_stereo_logging(self):
        self.write(2)
        outputs = ("--peaks", "peaks", "--refine", "--tracks", "tracks", "--pitch", "pitch",
                   "--png", "image", "--plot", "plot", "--features", "features",
                   "--spectrum", "bins", "--start-s", ".0005", "--quiet", "--force")
        self.invoke("--stereo", self.target, "--start-s", ".0005")
        reference = self.target.read_bytes()
        for mode in ("mid", "side"):
            with self.subTest(channel=mode):
                self.invoke("--channel", mode, *outputs)
                others = [self.work / name for name in
                          ("peaks", "tracks", "pitch", "image", "plot", "features", "bins")]
                expected = [path.read_bytes() for path in others]
                for path in others + [self.target]:
                    path.unlink()
                self.invoke("--channel", mode, *outputs, "--stereo", self.target)
                self.assertEqual(self.target.read_bytes(), reference)
                for path, prior in zip(others, expected):
                    self.assertEqual(path.read_bytes(), prior, path.name)

    def test_stereo_alone_does_not_enable_unrelated_output_options(self):
        self.write(2)
        self.target.write_bytes(b"previous result")
        for flags in (("--track-step", "3"), ("--track-gap", "2"), ("--refine",),
                      ("--pitch-low", "400"), ("--pitch-high", "900"),
                      ("--pitch-threshold", "0.5"), ("--log-frequency",),
                      ("--max-width", "32"), ("--max-height", "8"), ("--channel", "3"),
                      ("--channel", "mid", "--channel", "side")):
            with self.subTest(flags=flags):
                self.unchanged("--force", "--stereo", self.target, *flags)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
