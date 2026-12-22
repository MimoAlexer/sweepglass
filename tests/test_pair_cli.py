"""End-to-end routing and option contracts for ordered channel pairs."""

import csv
import json
from pathlib import Path
import random
import struct
import subprocess
import sys
import tempfile
import unittest


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
RATE, START, END = 8192, 17, 418
MASK = 0x60F  # FL, FR, FC, LFE, SL, SR. Speaker bit 10 is stored channel 6.
GRID = ("--start-sample", START, "--end-sample", END, "--fft", 128, "--window", 64,
        "--hop", 23, "--min-hz", 256, "--max-hz", 1920)
PAIR_OUTPUTS = ("delay", "coherence", "aligned-audio", "stereo")


def recording(channels=6, mask=MASK):
    rng = random.Random(5931)
    data = [[rng.randint(-20000, 20000) for _ in range(480)] for _ in range(channels)]
    if channels >= 6:
        # FC is a delayed copy of SR, making the pair order observable.
        data[2] = [0] * 3 + data[5][:-3]
    stride = channels * 2
    fmt = struct.pack("<HHIIHH", 1 if mask is None else 0xfffe, channels,
                      RATE, RATE * stride, stride, 16)
    if mask is not None:
        fmt += struct.pack("<HHI", 22, 16, mask)
        fmt += bytes.fromhex("01000000 0000 1000 8000 00aa00389b71")
    pack = struct.Struct("<" + "h" * channels).pack
    pcm = b"".join(pack(*samples) for samples in zip(*data))
    body = b"WAVEfmt " + struct.pack("<I", len(fmt)) + fmt
    body += b"data" + struct.pack("<I", len(pcm)) + pcm
    return b"RIFF" + struct.pack("<I", len(body)) + body


class PairCliTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="sweepglass pair ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "surround recording.wav"
        self.source.write_bytes(recording())

    def snapshot(self):
        return {p.name: (p.stat().st_ino, p.stat().st_mtime_ns, p.read_bytes())
                for p in self.root.iterdir()}

    def invoke(self, *args, code=0):
        before = self.snapshot() if code or "--inspect" in args else None
        command = [BINARY, self.source, *GRID, *args]
        p = subprocess.run(list(map(str, command)), cwd=self.root, capture_output=True,
                           text=True, timeout=12)
        self.assertEqual(p.returncode, code, f"{command!r}\n{p.stderr}")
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

    def exports(self, names, *args):
        paths = {name: self.root / ("result." + name) for name in names}
        flags = [item for name, path in paths.items() for item in ("--" + name, path)]
        self.invoke(*flags, *args, "--quiet")
        self.assertEqual(set(self.root.iterdir()), {self.source, *paths.values()})
        results = {name: path.read_bytes() for name, path in paths.items()}
        for path in paths.values():
            path.unlink()
        return results

    def plan(self, pair, *args, lag=0):
        info = json.loads(self.invoke("--inspect", *args))
        self.assertEqual(info["pair"], None if pair is None else dict(left=pair[0], right=pair[1]))
        frames = 1 + (END - START - 64) // 23
        bins = 1 + (1920 - 256) // (RATE // 128)
        for key, rows in (("stereo_rows", frames), ("delay_rows", frames), ("coherence_rows", bins)):
            self.assertEqual(info["csv"][key], None if pair is None else rows, key)
        aligned = info["aligned_audio"]
        if pair is None:
            self.assertIsNone(aligned)
        else:
            self.assertIs(aligned["fits_limits"], True)
            self.assertEqual(aligned["channels"], 2)
            self.assertEqual(aligned["samples"], END - START - abs(lag))
            self.assertEqual(aligned["left_start_sample"], START + max(0, -lag))
            self.assertEqual(aligned["right_start_sample"], START + max(0, lag))
            self.assertIs(aligned["invert_right"], "--invert-right" in args)
        return info

    def test_planning_resolves_speaker_positions_and_preserves_order(self):
        help_text = subprocess.check_output([BINARY, "--help"], text=True, timeout=10)
        for flag in ("--pair", "--channel", "--inspect", *("--" + n for n in PAIR_OUTPUTS)):
            self.assertIn(flag, help_text)
        self.plan(None)
        for value, expected in (("FL,SR", (1, 6)), ("6,3", (6, 3)), ("sR,fC", (6, 3)),
                                ("sl,4", (5, 4)), ("2,LfE", (2, 4)), ("FC,SR", (3, 6))):
            with self.subTest(pair=value):
                info = self.plan(expected, "--pair", value)
                self.assertEqual(info["selection"]["channel"], "mix")
                self.assertEqual(info["csv"]["channel_stats_rows"], 6)
        for mode in ("mid", "side"):
            info = self.plan((6, 3), "--channel", mode, "--pair", "sR,3",
                             "--lag-samples", -4, "--invert-right", lag=-4)
            self.assertEqual(info["selection"]["channel"], mode)
        self.source.write_bytes(recording(3, 0x80000401))
        self.plan((3, 2), "--pair", "3,SR")

    def test_default_pair_only_for_two_channels_and_no_inferred_speakers(self):
        for count, mask in ((1, None), (2, None), (2, 0), (6, None), (6, 0)):
            with self.subTest(channels=count, mask=mask):
                self.source.write_bytes(recording(count, mask))
                self.plan((1, 2) if count == 2 else None)
                self.invoke("--inspect", "--pair", "FL,FR", code=2)
                self.invoke("--pair", "1,FR", "--delay", "result.csv", code=2)
                if count == 1:
                    self.invoke("--inspect", "--pair", "1,2", code=2)
                else:
                    self.plan((count, 1), "--pair", f"{count},1")
        self.source.write_bytes(recording(2, 0x204))  # FC, SL
        self.plan((1, 2))
        self.plan((2, 1), "--pair", "Sl,fC")
        default = self.exports(PAIR_OUTPUTS, "--channel", "side")
        self.assertEqual(self.exports(PAIR_OUTPUTS, "--pair", "1,2"), default)
        self.assertNotEqual(self.exports(("aligned-audio",), "--pair", "2,1")["aligned-audio"],
                            default["aligned-audio"])

    def test_single_consumers_equal_the_combined_run_and_reversal_flips_delay(self):
        common = ("--pair", "6,3")
        standalone = {name: self.exports((name,), *common)[name] for name in PAIR_OUTPUTS}
        together = self.exports(PAIR_OUTPUTS, "--pair", "sr,Fc", "--channel", "FL")
        for name in PAIR_OUTPUTS:
            self.assertEqual(standalone[name], together[name], name)
        reverse = self.exports(PAIR_OUTPUTS, "--pair", "3,SR")
        for results, expected in ((together, 3), (reverse, -3)):
            rows = list(csv.DictReader(results["delay"].decode("ascii").splitlines()))
            self.assertEqual(len(rows), 1 + (END - START - 64) // 23)
            self.assertEqual({int(row["lag_samples"]) for row in rows}, {expected})
        self.assertNotEqual(together["aligned-audio"], reverse["aligned-audio"])
        for mode in ("mid", "side"):
            with self.subTest(mode=mode):
                options = ("--channel", mode, "--pair", "sR,3")
                audio = self.exports(("audio",), *options)
                mixed = self.exports((*PAIR_OUTPUTS, "audio"), *options)
                self.assertEqual(mixed["audio"], audio["audio"])
                for name in PAIR_OUTPUTS:
                    self.assertEqual(mixed[name], together[name], name)
        corrected = ("--invert-right", "--lag-samples", "+3")
        pair_only = self.exports(("aligned-audio",), *common, *corrected)
        bundle = self.exports(PAIR_OUTPUTS, *corrected, "--pair", "SR,3", "--max-lag", 9)
        self.assertEqual(bundle["aligned-audio"], pair_only["aligned-audio"])

    def test_pair_does_not_redirect_mix_single_channel_or_all_channel_statistics(self):
        outputs = ("audio", "band-audio", "features", "psd", "spectrum", "peaks",
                   "channel-stats", "envelope")
        for selector in ((), ("--channel", "mix"), ("--channel", 2), ("--channel", "SL")):
            with self.subTest(selector=selector):
                baseline = self.exports(outputs, *selector)
                combined = self.exports((*outputs, *PAIR_OUTPUTS), *selector, "--pair", "sR,FC",
                                        "--lag-samples", -3, "--invert-right")
                for name in outputs:
                    self.assertEqual(combined[name], baseline[name], name)
                stats = list(csv.DictReader(combined["channel-stats"].decode("ascii").splitlines()))
                self.assertEqual([int(row["channel"]) for row in stats], list(range(1, 7)))
        mid = self.exports(("audio",), "--pair", "6,3", "--channel", "mid")
        self.assertNotEqual(mid["audio"], self.exports(("audio",))["audio"])

    def test_pair_and_dependent_consumers_cannot_be_silently_ignored(self):
        for flags in (("--audio", "a"), ("--channel-stats", "a"), ("--channel", "mix", "--psd", "a"),
                      ("--channel", "SL", "--features", "a"), ("--channel", 6, "--audio", "a")):
            with self.subTest(unrelated=flags):
                self.invoke("--pair", "6,3", *flags, code=2)
        for name in PAIR_OUTPUTS:
            with self.subTest(consumer=name):
                self.invoke("--" + name, "pair output", "--audio", "new.wav", code=2)
        for mode in ("mid", "side"):
            self.invoke("--channel", mode, "--inspect", code=2)
            self.invoke("--channel", mode, "--audio", "new.wav", code=2)
        for flags in (("--inspect", "--lag-samples", 0), ("--inspect", "--invert-right"),
                      ("--pair", "6,3", "--stereo", "a", "--invert-right"),
                      ("--pair", "6,3", "--coherence", "a", "--max-lag", 4),
                      ("--pair", "6,3", "--inspect", "--delay", "a"),
                      ("--pair", "6,3", "--channel", 7, "--delay", "a")):
            with self.subTest(args=flags):
                self.invoke(*flags, code=2)
        self.source.write_bytes(recording(2, None))
        self.invoke("--pair", "1,2", "--audio", "a", code=2)

    def test_malformed_unresolved_and_duplicate_pairs_cannot_replace_files(self):
        target = self.root / "prior.csv"
        target.write_bytes(b"previous export")
        for args in (("--inspect", "--pair"), ("--inspect", "--pair", ""),
                     ("--inspect", "--pair", "1,2", "--pair", "3,4"),
                     ("--pair", "--inspect")):
            self.invoke(*args, code=2)
        for pair in ("1", ",", ",2", "1,", "1,,2", "1,2,3", "FL/SR", "5:2", "0,1", "1,-1",
                     "1.5,2", "1,7", "65536,1", "1,18446744073709551616", "mix,2", "1,mid",
                     "side,FC", "unknown,SR", "FL,BL", "BR,FR", "1,1", "6,SR", "fC,3", "SL,sl"):
            with self.subTest(pair=pair):
                self.invoke("--pair", pair, "--inspect", code=2)
                self.invoke("--pair", pair, "--force", "--quiet", "--delay", target,
                            "--aligned-audio", "new.wav", "--channel", "side", code=2)
        valid = ("--pair", "6,FC", "--aligned-audio", "new.wav")
        self.invoke(*valid, "--stereo", target, code=1)
        self.invoke(*valid, "--delay", self.source, "--force", code=1)
        self.invoke(*valid, "--coherence", "./new.wav", "--force", code=1)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
