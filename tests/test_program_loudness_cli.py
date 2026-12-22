"""Multi-channel loudness selection through the native executable."""

import json
import math
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
MODE = "--loudness-mode"
METER = ("loudness", "loudness-history")
# FL, FR, FC, LFE, BL, BR, SL, SR in order of stored samples.
MASK = 0x63f
GAINS = (1024, -1024, 4096, 8192, 384, 512, -2048, 112)
PROGRAM = [1, 1, 1, 0, 1.41, 1.41, 1.41, 1.41]
START, COUNT = 17, 3259
PEERS = ("png", "plot", "peaks", "tracks", "features", "spectrum", "psd", "pitch",
         "events", "labels", "stereo", "coherence", "channel-stats", "waveform",
         "envelope", "delay", "bands", "band-plot", "flux", "onsets", "onset-labels",
         "harmonics", "notes", "note-labels", "midi", "cues", "audio", "aligned-audio",
         "noise-profile", "band-audio", "residual-audio", "float-audio", "matrix", "complex-matrix", "npz",
         "compare", "compare-frames", "pair-audio", "difference-audio", "compare-summary",
         "error-ranges", "error-labels")


def recording(gains=GAINS, mask=MASK, bad_tail=False):
    channels = len(gains)
    width = 4 if bad_tail else 2
    stride = width * channels
    fmt = struct.pack("<HHIIHH", 1 if mask is None else 0xfffe, channels,
                      8000, 8000 * stride, stride, width * 8)
    if mask is not None:
        fmt += struct.pack("<HHII", 22, width * 8, mask, 3 if bad_tail else 1)
        fmt += bytes.fromhex("0000 1000 8000 00aa00389b71")
    pack = struct.Struct("<" + ("f" if bad_tail else "h") * channels).pack
    scale = 32768 if bad_tail else 1
    block = b"".join(pack(*(v * k / scale if bad_tail else v * k for v in gains))
                     for k in (0, 1, 2, 1, 0, -1, -2, -1))
    n = START + COUNT
    data = bytearray((block * (n // 8 + 1))[:n * stride])
    if bad_tail:
        # LFE has zero program weight and does not belong to the selected pair.
        struct.pack_into("<f", data, (n - 1) * stride + 3 * width, float("nan"))
    body = b"WAVEfmt " + struct.pack("<I", len(fmt)) + fmt + struct.pack("<4sI", b"data", len(data)) + data
    return b"RIFF" + struct.pack("<I", len(body)) + body


class ProgramLoudnessCliTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="private_loudness_66 ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "private_take_F37.wav"
        self.source.write_bytes(recording())
        self.crop = ("--start-sample", START)

    def snapshot(self):
        return {p.name: (p.stat().st_ino, p.stat().st_mtime_ns, p.read_bytes())
                for p in self.root.iterdir()}

    def invoke(self, *args, code=0):
        before = self.snapshot() if code in (1, 2) else None
        cmd = [str(item) for item in (BINARY, self.source, *args)]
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

    def plan(self, *args):
        before = self.snapshot()
        result = json.loads(self.invoke(*self.crop, "--inspect", *args))
        self.assertEqual(self.snapshot(), before)
        return result

    def meter(self, *args, names=METER):
        return self.export(names, *self.crop, *args, "--quiet")[1]

    def check_route(self, mode, weights, *args):
        flags = (MODE, mode, *args)
        plan = self.plan(*flags)
        report = json.loads(self.meter(*flags, names=("loudness",))["loudness"])
        for item in (plan["loudness"], report):
            self.assertEqual(item["channel"], mode)
            self.assertEqual(item["channel_weights"], weights)
            self.assertEqual(item["history_rows"], 4)
        return plan, report

    def test_default_signal_is_unchanged_and_pair_is_an_independent_consumer(self):
        args = ("--channel", "fl")
        default = self.meter(*args)
        self.assertEqual(self.meter(*args, MODE, "signal"), default)
        self.assertEqual(self.plan(*args), self.plan(*args, MODE, "signal"))
        self.assertNotIn("channel_weights", json.loads(default["loudness"]))
        self.assertNotIn("channel_weights", self.plan(*args)["loudness"])
        self.assertNotIn("channel", self.plan(*args)["loudness"])
        flags = (MODE, "pair", "--pair", "sR,Fc", "--channel", "LFE")
        plan, _ = self.check_route("pair", [0, 0, 1, 0, 0, 0, 0, 1], *flags[2:])
        self.assertEqual(plan["selection"]["channel"], "LFE")
        self.assertEqual(plan["pair"], {"left": 8, "right": 3})
        both = self.meter(*flags)
        self.assertEqual(self.meter(*flags, names=("loudness-history",))["loudness-history"],
                         both["loudness-history"])
        self.assertEqual(self.meter(MODE, "pair", "--pair", "3,8", "--channel", "side"), both)

    def test_program_weight_order_and_independent_non_canceling_channels(self):
        self.check_route("program", PROGRAM, "--channel", "LFE")
        # Missing speaker bits must not shift the weights into fixed slots.
        self.source.write_bytes(recording((4096, 0, 512), 0x418))  # LFE, BL, SR
        self.check_route("program", [0, 1.41, 1.41])
        self.assertEqual(self.meter(MODE, "program", names=("loudness-history",))["loudness-history"],
                         self.meter(MODE, "program")["loudness-history"])
        # A loud LFE alone vanishes from program, but remains in a requested pair.
        self.source.write_bytes(recording((0, 0, 0, 8192, 0, 0, 0, 0)))
        _, muted = self.check_route("program", PROGRAM, "--channel", "LFE")
        _, audible = self.check_route("pair", [1, 0, 0, 1, 0, 0, 0, 0], "--pair", "LFE,FL")
        self.assertIsNone(muted["integrated_lufs"])
        self.assertTrue(math.isfinite(audible["integrated_lufs"]))
        for mask in (None, 0):
            with self.subTest(mask=mask):
                self.source.write_bytes(recording((1024,), mask))
                self.check_route("program", [1])
                self.source.write_bytes(recording((1024, -1024), mask))
                mixed = json.loads(self.meter()["loudness"])
                self.assertIsNone(mixed["integrated_lufs"])
                left = json.loads(self.meter("--channel", 1)["loudness"])
                for mode in ("pair", "program"):
                    _, report = self.check_route(mode, [1, 1])
                    self.assertAlmostEqual(report["integrated_lufs"] - left["integrated_lufs"],
                                           10 * math.log10(2), places=7)

    def test_program_rejects_ambiguous_layouts_but_explicit_pair_remains_valid(self):
        for mask, channels in ((None, 3), (0, 4), (8, 1), (0x41, 2), (0x100, 1), (0x80000001, 2)):
            with self.subTest(mask=mask, channels=channels):
                self.source.write_bytes(recording(tuple(range(1024, 1024 + channels)), mask))
                self.invoke(MODE, "program", "--inspect", code=2)
                for name in METER:
                    self.invoke(MODE, "program", "--" + name, "new", "--features", "peer", code=2)
                self.meter(MODE, "signal")
                if channels >= 2:
                    self.check_route("pair", [1] + [0] * (channels - 2) + [1], "--pair", f"1,{channels}")
                if channels != 2:
                    self.invoke(MODE, "pair", "--inspect", code=2)

    def test_combined_noise_comparison_and_exports_keep_their_own_routes(self):
        room = self.root / "room.wav"
        reference = self.root / "comparison.wav"
        room.write_bytes(recording())
        reference.write_bytes(recording())
        args = (*self.crop, "--channel", "side", "--pair", "SR,FC", "--summary",
                "--noise-file", room, "--noise-channel", "SL", "--noise-range", "0:256",
                "--reference", reference, "--reference-channel", "FL", "--check-error", .001,
                "--error-gap", 2, "--embed-cues", "errors", "--mark-errors",
                "--fft", 256, "--hop", 128, "--max-width", 4, "--max-height", 8,
                "--columns", 16, "--fundamental-hz", 250)
        baseline, peers = self.export(PEERS, *args, code=3)
        self.assertEqual(json.loads(baseline)["channel"], "side")
        for mode in ("pair", "program"):
            summary, files = self.export((*PEERS, *METER), *args, MODE, mode, code=3)
            self.assertEqual(summary, baseline)
            for name, data in peers.items():
                self.assertEqual(files[name], data, name)
            controls = ("--pair", "8,3") if mode == "pair" else ()
            for name, data in self.meter(MODE, mode, *controls).items():
                self.assertEqual(files[name], data, name)

    def test_dependencies_and_file_safety(self):
        self.assertIn(MODE, subprocess.check_output([BINARY, "--help"], text=True, timeout=10))
        prior = self.root / "prior.json"
        prior.write_bytes(b"private report")
        for mode in ("signal", "pair", "program"):
            self.invoke(MODE, mode, "--summary", code=2)
            self.invoke(MODE, mode, "--features", prior, "--force", code=2)
        for mode in ("program", "signal"):
            self.invoke(MODE, mode, "--pair", "FC,FR", "--loudness", "unused", code=2)
        for args in ((), ("",), ("stereo",), ("program", MODE, "program"), ("pair",),
                     ("pair", "--pair", "FC,3"), ("pair", "--pair", "SL,9")):
            self.invoke("--loudness", prior, "--force", MODE, *args, code=2)
        for mode in ("pair", "program"):
            flags = (MODE, mode, "--pair", "FL,FR", "--stereo", "peer")
            self.invoke(*flags, "--loudness", prior, code=1)
            self.invoke(*flags, "--loudness", self.source, "--force", code=1)
            self.invoke(*flags, "--loudness", prior, "--loudness-history", "./prior.json", "--force", code=1)
        for option in ("--noise-file", "--reference"):
            extra = ("--noise-profile", "new") if option == "--noise-file" else ("--compare", "new")
            other = self.root / "protected.wav"
            other.write_bytes(recording())
            self.invoke(option, other, *extra, MODE, "program", "--loudness", other, "--force", code=1)

    def test_malformed_unweighted_channel_after_final_tick_still_blocks_publication(self):
        self.source.write_bytes(recording(bad_tail=True))
        args = (*self.crop, "--allow-float", "--channel", "fl", "--fft", 256, "--hop", 128)
        self.invoke(*args, "--features", "frames", "--quiet")
        (self.root / "old").write_bytes(b"keep")
        for flags in ((MODE, "program"), (MODE, "pair", "--pair", "FL,SR")):
            for outputs in (("--loudness", "old"), ("--loudness-history", "old"),
                            ("--loudness", "old", "--loudness-history", "next", "--features", "frames")):
                msg = self.invoke(*args, *flags, *outputs, "--force", code=1)
                self.assertIn(f"sample {START + COUNT - 1}", msg)
                self.assertIn("channel 4", msg)
            self.invoke(*args, *flags, "--loudness", "old", "--end-sample", START + COUNT - 1,
                        "--quiet", "--force")


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
