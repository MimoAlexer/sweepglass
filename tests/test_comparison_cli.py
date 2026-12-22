"""Independent WAV reference selection, inspection and publication checks."""

import csv
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
HEADER = ("bin,frequency_hz,frames,reference_psd_per_hz,input_psd_per_hz,"
          "difference_psd_per_hz,change_db,coherence,phase_deg")
GRID = ("--fft", 256, "--window", 128, "--hop", 37, "--min-hz", 256, "--max-hz", 2048)
CROP = ("--start-sample", 13, "--end-sample", 668)
MAIN = (*GRID, *CROP, "--channel", 1)
PEERS = ("png", "plot", "peaks", "tracks", "features", "spectrum", "psd", "pitch",
         "events", "labels", "stereo", "coherence", "channel-stats", "waveform",
         "envelope", "delay", "bands", "band-plot", "flux", "onsets", "onset-labels",
         "harmonics", "notes", "note-labels", "midi", "cues", "audio", "aligned-audio",
         "noise-profile", "band-audio", "residual-audio", "float-audio", "matrix", "complex-matrix", "npz")


def recording(*, channels=2, count=1024, rate=8192, bits=16, valid=16, ext=True,
              wide=False, bad=None):
    # Identical dyadic signal values for PCM and IEEE, with distinct channel levels.
    tag = 1 if bits == 16 else 3
    stride = channels * bits // 8
    fmt = struct.pack("<HHIIHH", 0xfffe if ext else tag, channels, rate, rate * stride, stride, bits)
    if ext:
        fmt += struct.pack("<HHII", 22, valid if tag == 1 else bits, (1 << channels) - 1, tag)
        fmt += bytes.fromhex("0000 1000 8000 00aa00389b71")
    data = bytearray()
    for i in range(count):
        for c in range(channels):
            level = (0, 8192, 16384, -4096, 0, -8192, -16384, 4096)[(i + 3 * c) % 8]
            level >>= c + int(i >= 750)
            if (i, c + 1) == bad:
                if bits == 16:
                    data.extend(struct.pack("<h", level | 1))
                else:
                    data.extend(struct.pack("<I", 0x7f800001))
            elif tag == 1:
                data.extend(struct.pack("<h", level))
            else:
                data.extend(struct.pack("<f" if bits == 32 else "<d", level / 32768))
    body = b"fmt " + struct.pack("<I", len(fmt)) + fmt
    body += b"data" + struct.pack("<I", 0xffffffff if wide else len(data)) + data
    if wide:
        ds = struct.pack("<4sIQQQI", b"ds64", 28, 40 + len(body), len(data), count, 0)
        return b"RF64" + bytes([255]) * 4 + b"WAVE" + ds + body
    return b"RIFF" + struct.pack("<I", len(body) + 4) + b"WAVE" + body


def rows(data):
    return list(csv.DictReader(data.decode().splitlines()))


class ComparisonCliTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="private_B49 ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "take_G08.wav"
        self.source.write_bytes(recording())
        self.reference = self.root / "reference F17.wav"
        self.reference.write_bytes(recording(channels=3, valid=12, count=1536, wide=True))
        self.room = self.root / "room_L52.wav"
        self.room.write_bytes(recording())
        self.ref = ("--reference", self.reference)
        self.target = self.root / "difference_Q22.csv"
        self.target.write_bytes(b"prior table")
        self.compare = ("--compare", self.target)

    def snapshot(self):
        state = {}
        for path in self.root.iterdir():
            stat = path.stat()
            data = path.read_bytes()
            state[path.name] = stat.st_ino, stat.st_size, stat.st_mtime_ns, data
        return state

    def invoke(self, *args, code=0, source=None):
        before = self.snapshot() if code or "--inspect" in args else None
        cmd = [BINARY, source or self.source, *args]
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

    def export(self, names, *args, summary=False, source=None):
        with tempfile.TemporaryDirectory(dir=self.root) as folder:
            paths = {name: Path(folder) / name for name in names}
            flags = [item for name, path in paths.items() for item in ("--" + name, path)]
            text = self.invoke(*args, *flags, "--summary" if summary else "--quiet", source=source)
            self.assertEqual(set(Path(folder).iterdir()), set(paths.values()))
            data = {name: path.read_bytes() for name, path in paths.items()}
            return (data, text) if summary else data

    def test_read_only_plan_defaults_and_exact_reference_end(self):
        basic = (*GRID, *CROP, "--channel", "side", "--pair", "fr,fl", "--inspect")
        plain = json.loads(self.invoke(*basic))
        self.assertNotIn("comparison", plain)
        self.assertNotIn("comparison_rows", plain["csv"])
        for controls, channel, start in (
            ((), "mix", 13),
            (("--reference-channel", 2, "--reference-start", 0), "2", 0),
            (("--reference-channel", "fc", "--reference-start", 881), "FC", 881),
        ):
            raw = self.invoke(*basic, *self.ref, *controls)
            for path in (self.root, self.reference, self.source):
                self.assertNotIn(path.name, raw)
            plan = json.loads(raw)
            self.assertEqual(plan.pop("comparison"), {
                "channel": channel, "sample_rate_hz": 8192, "channels": 3,
                "bits_per_sample": 16, "valid_bits_per_sample": 12, "encoding": "integer_pcm",
                "container": "RF64", "samples_per_channel": 1536, "start_sample": start,
                "end_sample_exclusive": start + 655, "samples": 655,
                "pair_audio": {**plan["float_audio"], "channels": 2,
                               "data_bytes": 655 * 16, "file_bytes": 58 + 655 * 16},
                "difference_audio": plan["float_audio"],
            })
            self.assertEqual(plan["csv"].pop("error_ranges_upper_bound"), 328)
            self.assertEqual(plan["csv"].pop("comparison_rows"), 57)
            self.assertEqual(plan["csv"].pop("comparison_frame_rows"), plan["stft"]["frames"])
            self.assertEqual(plan, plain)
        self.invoke(*basic, *self.ref, "--reference-start", 882, code=2)
        self.reference.write_bytes(recording(count=655))
        self.invoke(*basic, *self.ref, code=2)
        self.invoke(*basic, *self.ref, "--reference-start", 0)

    def test_table_order_and_independent_routing_match_standalone_psd(self):
        def compare(*controls):
            return self.export(("compare",), *MAIN, *self.ref, *controls)["compare"]

        default = compare()
        self.assertEqual(default, compare("--reference-channel", "mix", "--reference-start", 13))
        explicit = ("--reference-start", 881, "--reference-channel", "fc")
        actual = compare(*explicit)
        self.assertNotEqual(default, actual)
        self.assertEqual(actual, compare("--reference-start", 881, "--reference-channel", 3))
        self.assertEqual(actual.splitlines()[0].decode(), HEADER)
        table = rows(actual)
        self.assertEqual([int(r["bin"]) for r in table], list(range(8, 65)))
        self.assertEqual({int(r["frames"]) for r in table}, {15})
        primary = rows(self.export(("psd",), *MAIN)["psd"])
        ref = self.export(("psd",), *GRID, "--start-sample", 881, "--channel", 3,
                          source=self.reference)
        for row, x, y in zip(table, primary, rows(ref["psd"])):
            self.assertEqual(row["frequency_hz"], x["frequency_hz"])
            for key, item in (("input_psd_per_hz", x), ("reference_psd_per_hz", y)):
                self.assertAlmostEqual(float(row[key]), float(item["psd_per_hz"]), delta=1e-15)
        for path in (self.root, self.reference, self.source):
            self.assertNotIn(path.name.encode(), actual)
        self.reference.write_bytes(recording(count=3))
        tiny = self.export(("compare",), *GRID, *self.ref, "--reference-start", 0,
                           "--start-sample", 40, "--end-sample", 43)
        self.assertEqual({r["frames"] for r in rows(tiny["compare"])}, {"1"})

    def test_all_companion_exports_and_summary_are_independent(self):
        args = (*MAIN, "--phase", "--refine", "--reassign", "--reassign-image",
                "--noise-file", self.room, "--noise-channel", "fr", "--noise-range", "710:960",
                "--noise-estimator", "robust", "--fundamental-hz", 256, "--overlay-tracks", 2,
                "--mark-events", "--mark-onsets", "--mark-cues", "--embed-cues", "notes",
                "--log-frequency", "--max-width", 7, "--max-height", 16)
        self.assertEqual(len(set(PEERS)), 35)
        reference = (*self.ref, "--reference-start", 881, "--reference-channel", "FC")
        old, summary = self.export(PEERS, *args, summary=True)
        new, report = self.export((*PEERS, "compare"), *args, *reference, summary=True)
        self.assertEqual(summary, report)
        for name, data in old.items():
            self.assertEqual(data, new[name], name)
        self.assertEqual(new["compare"], self.export(("compare",), *MAIN, *reference)["compare"])

    def test_mid_side_float_and_integer_references(self):
        tables = {}
        for channel in ("mid", "side"):
            options = (*MAIN, *self.ref, "--reference-channel", channel)
            self.source.write_bytes(recording())
            self.reference.write_bytes(recording())
            tables[channel] = self.export(("compare",), *options)
            for target, ref in ((16, 32), (64, 16), (32, 64)):
                self.source.write_bytes(recording(bits=target))
                self.reference.write_bytes(recording(bits=ref))
                self.invoke(*options, "--inspect", code=1)
                self.invoke(*options, *self.compare, "--force", code=1)
                plan = json.loads(self.invoke(*options, "--inspect", "--allow-float"))
                expected = "integer_pcm" if ref == 16 else "ieee_float"
                self.assertEqual(plan["comparison"]["encoding"], expected)
                self.assertEqual(plan["comparison"]["channel"], channel)
                self.assertEqual(tables[channel], self.export(("compare",), *options, "--allow-float"))
        self.assertNotEqual(tables["mid"], tables["side"])

    def test_usage_requirements_and_mismatches(self):
        help_text = subprocess.check_output([BINARY, "--help"], text=True, timeout=10)
        for flag in ("--compare", "--reference", "--reference-channel", "--reference-start"):
            self.assertIn(flag, help_text)
        for controls in (
            ("--compare", "out"), self.ref, (*self.ref, "--summary"), (*self.ref, "--features", "out"),
            (*self.ref, "--compare"), (*self.ref, "--compare", ""),
            ("--inspect", "--reference-channel", 1), ("--inspect", "--reference-start", 0),
            (*self.ref, "--inspect", "--compare", "out"), (*self.ref, *self.ref, "--inspect"),
            (*self.ref, "--compare", "one", "--compare", "two"),
            (*self.ref, "--inspect", "--reference-channel", "mid"),
            (*self.ref, "--inspect", "--reference-channel", "side", "--pair", "1,2"),
        ):
            with self.subTest(controls=controls):
                self.invoke(*MAIN, *controls, code=2)
        for flag, values in (("--reference-channel", (0, -1, 4, "lfe", "1,2", "1.5", "")),
                             ("--reference-start", (-1, "0.5", "1:7", "", 882, 1 << 64))):
            for value in values:
                with self.subTest(option=flag, value=value):
                    self.invoke(*MAIN, *self.ref, flag, value, *self.compare, "--force", code=2)
        self.reference.write_bytes(recording(ext=False))
        self.invoke(*MAIN, *self.ref, "--reference-channel", "FL", "--inspect", code=2)
        self.reference.write_bytes(recording(rate=8000))
        self.invoke(*MAIN, *self.ref, "--inspect", code=2)
        self.invoke(*MAIN, *self.ref, *self.compare, "--force", "--summary", code=2)

    def test_bad_reference_only_fails_when_decoded(self):
        group = (*self.compare, "--fft", 256, "--window", 128, "--hop", 37,
                 "--summary", "--force", "--png", "new.png", "--features", "new.csv")
        self.invoke(*group, "--reference", "absent.wav", code=1)
        self.reference.write_bytes(b"truncated")
        self.invoke(*group, *self.ref, code=1)
        for bits in (16, 32):
            self.reference.write_bytes(recording(channels=3, valid=12, count=1536, wide=True,
                                                  bits=bits, bad=(943, 3)))
            # Validate all channels in each decoded frame, even when the bad
            # channel is not selected and lies past the main selection.
            reference = (*self.ref, "--reference-channel", 1, "--allow-float")
            self.export(("compare",), *MAIN, *reference)
            shifted = (*reference, "--reference-start", 881)
            self.invoke(*MAIN, *shifted, "--inspect")
            error = self.invoke(*CROP, *group, *shifted, code=1)
            self.assertIn("sample 943", error)
            self.assertIn("channel 3", error)
        self.source.write_bytes(recording(valid=12, bad=(300, 2)))
        self.reference.write_bytes(recording())
        error = self.invoke(*CROP, *group, *self.ref, "--channel", 1, code=1)
        self.assertIn("sample 300", error)

    def test_force_respects_three_input_paths_and_output_aliases(self):
        args = (*MAIN, *self.ref)
        self.invoke(*args, *self.compare, "--matrix", "new", code=1)
        self.invoke(*args, *self.compare, "--psd", "./" + self.target.name, "--force", code=1)
        self.invoke(*args, *self.compare, "--features", "missing/peer", "--force", code=1)
        status = self.invoke(*args, *self.compare, "--force")
        self.assertIn(self.target.name, status)
        self.assertEqual(self.target.read_text().splitlines()[0], HEADER)
        group = (*args, "--noise-file", self.room, "--noise-profile", "new.csv", "--force")
        for original in (self.source, self.reference, self.room):
            self.invoke(*group, "--compare", "./" + original.name, "--quiet", code=1)
            self.invoke(*group, *self.compare, "--audio", original, "--summary", code=1)
        try:
            os.link(self.reference, self.root / "alias.wav")
        except (OSError, NotImplementedError) as error:
            self.skipTest(f"hard links unavailable: {error}")
        self.invoke(*args, "--compare", "alias.wav", "--force", code=1)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
