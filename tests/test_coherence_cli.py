"""CLI integration of stereo coherence with independent per-channel PSD runs."""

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
HEADER = ("bin,frequency_hz,frames,left_psd_per_hz,right_psd_per_hz,"
          "cross_real_per_hz,cross_imag_per_hz,coherence,phase_deg")
OTHERS = ("png", "plot", "peaks", "tracks", "features", "psd", "spectrum", "pitch",
          "stereo", "channel-stats", "events", "labels", "waveform", "envelope",
          "audio", "band-audio")
RATE, FFT, HOP = 12288, 128, 37
CROP = ("--start-sample", 17, "--end-sample", 1017)
BAND = ("--min-hz", 385, "--max-hz", 3072)


def masked_pair():
    # Two stored channels with a nonstandard declared layout: FC and SL.
    # Unequal levels, distinct tones and a small varying background make
    # channel swaps visible in the comparison against independent PSD runs.
    fmt = struct.pack("<HHIIHHHHI", 0xfffe, 2, RATE, RATE * 6, 6, 24, 22, 20, 0x204)
    fmt += bytes.fromhex("01000000 0000 1000 8000 00aa00389b71")
    data = bytearray()
    for j in range(1104):
        a = round(153600 * math.sin(math.tau * j / 16)) + (j * 103 % 197) - 98
        b = round(92160 * math.cos(math.tau * j / 8)) + (j * 77 % 127) - 63
        for x in (a, b):
            data.extend((x << 4).to_bytes(3, "little", signed=True))
    body = b"WAVEfmt " + struct.pack("<I", len(fmt)) + fmt
    body += b"data" + struct.pack("<I", len(data)) + data
    return b"RIFF" + struct.pack("<I", len(body)) + body


def read_rows(path):
    with path.open(newline="", encoding="ascii") as stream:
        reader = csv.DictReader(stream)
        return reader.fieldnames, list(reader)


class CoherenceCliTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="sweepglass coherence ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / "paired channels.wav"
        self.source.write_bytes(masked_pair())
        self.table = self.root / "paired densities.csv"

    def snapshot(self):
        return {p.name: (p.lstat().st_ino, p.lstat().st_mode,
                         os.readlink(p) if p.is_symlink() else p.read_bytes())
                for p in self.root.iterdir()}

    def invoke(self, *flags, code=0):
        cmd = [BINARY, self.source.name, "--fft", FFT, "--hop", HOP, *flags]
        before = self.snapshot() if code or "--inspect" in flags else None
        p = subprocess.run(list(map(str, cmd)), cwd=self.root, text=True,
                           capture_output=True, timeout=12)
        self.assertEqual(p.returncode, code, f"{cmd!r}\n{p.stderr}")
        if before is not None:
            self.assertEqual(self.snapshot(), before)
        if code or "--quiet" in flags:
            self.assertEqual(p.stdout, "")
        if code:
            self.assertIn("sweepglass:", p.stderr)
            self.assertNotIn(".sweepglass-", p.stderr)
            return p.stderr
        self.assertEqual(p.stderr, "")
        return p.stdout

    def rows(self):
        header, rows = read_rows(self.table)
        self.assertEqual(header, HEADER.split(","))
        self.assertTrue(rows)
        self.assertTrue(all(None not in row and None not in row.values() for row in rows))
        return rows

    def test_standalone_and_inspection_agree_with_separate_psd_exports(self):
        help_text = subprocess.check_output([BINARY, "--help"], text=True, timeout=10)
        self.assertIn("--coherence", help_text)
        for settings, bins, frames in (
            ((), range(65), 27),
            ((*CROP, *BAND), range(5, 33), 24),
            ((*CROP, "--min-hz", 768, "--max-hz", 768), [8], 24),
            (("--start-sample", 1077), range(65), 1),
        ):
            with self.subTest(options=settings):
                plan = json.loads(self.invoke("--inspect", *settings))
                self.assertEqual(plan["csv"]["coherence_rows"], len(bins))
                self.assertEqual(plan["csv"]["psd_rows"], len(bins))
                self.assertEqual(plan["stft"]["frames"], frames)
                summary = self.invoke("--coherence", self.table, *settings)
                self.assertIn(self.table.name, summary)
                self.assertEqual(set(self.root.iterdir()), {self.source, self.table})
                rows = self.rows()
                self.assertEqual([int(row["bin"]) for row in rows], list(bins))
                self.assertEqual({int(row["frames"]) for row in rows}, {frames})
                for channel, column in ((1, "left_psd_per_hz"), (2, "right_psd_per_hz")):
                    psd = self.root / "individual.csv"
                    self.invoke("--psd", psd, "--channel", channel, "--quiet", *settings)
                    reference = read_rows(psd)[1]
                    self.assertEqual(len(reference), len(rows))
                    for pair, single in zip(rows, reference):
                        self.assertEqual(int(pair["bin"]), int(single["bin"]))
                        self.assertEqual(float(pair["frequency_hz"]), float(single["frequency_hz"]))
                        self.assertEqual(int(pair["frames"]), int(single["frames"]))
                        actual, expected = float(pair[column]), float(single["psd_per_hz"])
                        self.assertTrue(math.isclose(actual, expected, rel_tol=2e-9, abs_tol=1e-24),
                                        f"bin {pair['bin']} {column}: {actual} vs {expected}")
                    psd.unlink()
                self.table.unlink()

    def test_coherence_always_uses_stored_pair_regardless_of_channel(self):
        args = (*CROP, *BAND, "--coherence", self.table, "--quiet")
        self.invoke(*args)
        expected = self.table.read_bytes()
        for channel in ("mix", "mid", "side", 1, 2, "fc", "sL"):
            with self.subTest(channel=channel):
                self.table.unlink()
                self.invoke(*args, "--channel", channel)
                self.assertEqual(self.table.read_bytes(), expected)
        for channel in ("FL", 3):
            self.invoke(*args, "--force", "--channel", channel, code=2)

    def test_cancelled_side_signal_still_has_two_original_auto_spectra(self):
        with wave.open(str(self.source), "wb") as out:
            out.setnchannels(2)
            out.setsampwidth(2)
            out.setframerate(RATE)
            out.writeframes(b"".join(struct.pack("<hh", v, v) for v in (0, 8192, 0, -8192)) * 96)
        side = self.root / "side.csv"
        self.invoke("--channel", "side", "--psd", side, "--coherence", self.table, "--quiet")
        self.assertTrue(all(float(row["psd_per_hz"]) == 0 for row in read_rows(side)[1]))
        tone = self.rows()[FFT // 4]
        self.assertGreater(float(tone["left_psd_per_hz"]), 0)
        self.assertGreater(float(tone["right_psd_per_hz"]), 0)

    def test_non_stereo_plan_is_null_and_forced_exports_are_preserved(self):
        self.table.write_bytes(b"prior result")
        for count in (1, 3, 8):
            with self.subTest(channels=count):
                with wave.open(str(self.source), "wb") as out:
                    out.setnchannels(count)
                    out.setsampwidth(2)
                    out.setframerate(RATE)
                    out.writeframes(bytes(256 * count * 2))
                plan = json.loads(self.invoke("--inspect", "--channel", count))
                self.assertIsNone(plan["csv"]["coherence_rows"])
                self.invoke("--coherence", "new.csv", code=2)
                self.invoke("--coherence", self.table, "--channel", count, "--force",
                            "--features", "new.csv", "--quiet", code=2)

    def test_all_other_outputs_are_independent_of_coherence(self):
        # The image omits DC and pools bins. Both spectral tables retain
        # the entire analysis grid. Other exports use a side-channel signal.
        settings = (*CROP, "--max-hz", 3456, "--quiet")
        self.invoke(*settings, "--coherence", self.table)
        baseline = self.table.read_bytes()
        self.assertEqual([int(row["bin"]) for row in self.rows()], list(range(37)))
        self.table.unlink()
        paths = {flag: self.root / ("result." + flag) for flag in OTHERS}
        outputs = [arg for name, path in paths.items() for arg in ("--" + name, path)]
        grouped = (*settings, *outputs, "--channel", "side", "--band-gain-db", -6,
                   "--mark-events", "--event-db", -38, "--top", 3, "--refine",
                   "--overlay-tracks", 2, "--floor-db", -54, "--log-frequency",
                   "--columns", 11, "--max-width", 5, "--max-height", 7)
        self.invoke(*grouped)
        expected = {flag: path.read_bytes() for flag, path in paths.items()}
        for path in paths.values():
            path.unlink()
        self.invoke("--coherence", self.table, *grouped)
        self.assertEqual(self.table.read_bytes(), baseline)
        for name, path in paths.items():
            self.assertEqual(path.read_bytes(), expected[name], name)
        self.assertEqual(set(self.root.iterdir()), {self.source, self.table, *paths.values()})

    def test_invalid_options_and_preflight_collisions(self):
        self.table.write_bytes(b"existing table")
        for flags in (("--coherence",), ("--coherence", ""), ("--coherence", "--quiet"),
                      ("--coherence", "first", "--coherence", "second"),
                      ("--inspect", "--coherence", "new"), ("--coherence", "new", "--inspect"),
                      ("--coherence", "new", "--refine"), ("--coherence", "new", "--columns", 5),
                      ("--coherence", "new", "--log-frequency"), ("--coherence", "new", "--event-db", -41)):
            with self.subTest(options=flags):
                self.invoke(*flags, code=2)
        error = self.invoke("--coherence", self.table, "--psd", "new.csv", "--quiet", code=1)
        self.assertIn(self.table.name, error)
        self.invoke("--coherence", self.source, "--force", "--stereo", "new.csv", code=1)
        self.invoke("--coherence", "absent/new.csv", "--psd", self.table, "--force", code=1)
        for flag in OTHERS:
            with self.subTest(output=flag):
                self.invoke("--coherence", "same", "--" + flag, "./same", "--force", code=1)
        original = self.source.read_bytes()
        self.invoke("--coherence", self.table, "--quiet", "--force")
        self.assertEqual(len(self.rows()), 65)
        self.assertEqual(self.source.read_bytes(), original)

    def test_link_aliases_remain_protected_with_force(self):
        peer = self.root / "prior.csv"
        peer.write_bytes(b"prior PSD")
        for source, symbolic in ((peer, False), (self.source, False),
                                 (self.source, True), (self.root / "missing", True)):
            with self.subTest(target=source.name, symbolic=symbolic):
                try:
                    if symbolic:
                        self.table.symlink_to(source.name)
                    else:
                        os.link(source, self.table)
                except (OSError, NotImplementedError) as error:
                    self.skipTest(f"required links unavailable: {error}")
                self.invoke("--psd", peer, "--coherence", self.table, "--force", code=1)
                self.table.unlink()


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
