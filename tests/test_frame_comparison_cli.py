"""Frame-wise comparisons, routing, shared lag limits and CLI publication safety."""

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
KEY = "compare-frames"
FLAG = "--" + KEY
HEADER = ("frame,start_sample,reference_start_sample,time_s,reference_time_s,valid_samples,"
          "reference_rms,input_rms,difference_rms,difference_peak,peak_offset,level_change_db,"
          "signal_error_db,correlation,max_lag,lag_samples,lag_ms,lag_correlation,runner_up_abs")
GRID = ("--fft", 256, "--window", 128, "--hop", 37, "--min-hz", 256, "--max-hz", 2048)
CROP = ("--start-sample", 13, "--end-sample", 668)
MAIN = (*GRID, *CROP, "--channel", 1)
PEERS = ("png", "plot", "peaks", "tracks", "features", "spectrum", "psd", "pitch",
         "events", "labels", "stereo", "coherence", "channel-stats", "waveform",
         "envelope", "delay", "bands", "band-plot", "flux", "onsets", "onset-labels",
         "harmonics", "notes", "note-labels", "midi", "cues", "audio", "aligned-audio",
         "noise-profile", "band-audio", "residual-audio", "float-audio", "matrix", "complex-matrix", "npz",
         "compare")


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


class FrameComparisonCliTests(unittest.TestCase):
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
        self.frame_output = (FLAG, self.target)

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

    def test_mono_standalone_matches_the_inspected_frame_grid(self):
        self.source.write_bytes(recording(channels=1, ext=False))
        self.reference.write_bytes(recording(channels=1, count=1536, wide=True))
        basic = (*GRID, *CROP)
        plain = json.loads(self.invoke(*basic, "--inspect"))
        self.assertNotIn("comparison_frame_rows", plain["csv"])
        args = (*basic, *self.ref, "--reference-start", 881)
        plan = json.loads(self.invoke(*args, "--inspect"))
        self.assertIsNone(plan["pair"])
        self.assertIsNone(plan["csv"]["delay_rows"])
        self.assertEqual(plan["csv"]["comparison_rows"], 57)
        self.assertEqual(plan["csv"]["comparison_frame_rows"], 15)
        path = self.root / "mono.csv"
        summary = self.invoke(FLAG, path, *args)
        self.assertIn(path.name, summary)
        data = path.read_bytes()
        self.assertEqual(data.splitlines()[0].decode(), HEADER)
        self.assertNotIn(self.source.name.encode(), data)
        self.assertNotIn(self.reference.name.encode(), data)
        table = rows(data)
        self.assertEqual(len(table), plan["stft"]["frames"])
        for i, row in enumerate(table):
            self.assertNotIn(None, row)
            self.assertNotIn(None, row.values())
            left, right = 13 + i * 37, 881 + i * 37
            self.assertEqual([int(row[k]) for k in ("frame", "start_sample", "reference_start_sample",
                                                   "valid_samples", "max_lag")],
                             [i, left, right, 128, 64])
            self.assertEqual(float(row["time_s"]), (left + 64) / 8192)
            self.assertEqual(float(row["reference_time_s"]), (right + 64) / 8192)
        self.invoke(*args, FLAG, "x", "--max-lag", 9, "--delay", "y", code=2)
        self.assertEqual(self.export((KEY,), *args, "--max-lag", 64)[KEY], data)
        default = self.export((KEY,), *basic, *self.ref)
        explicit = self.export((KEY,), *basic, *self.ref, "--reference-start", 13)
        self.assertEqual(default, explicit)
        self.assertNotEqual(data, default[KEY])

    def test_default_limit_and_clipping_follow_unpadded_samples(self):
        for window, count, requested, expected in (
            (16, 16, None, 8), (128, 128, 1, 1), (256, 256, None, 64),
            (256, 256, 128, 128), (128, 19, None, 9), (128, 19, 7, 7),
            (128, 19, 64, 9), (128, 1, 64, 0), (65536, 93, 32768, 46),
        ):
            with self.subTest(window=window, count=count, requested=requested):
                args = (*self.ref, "--fft", max(512, window), "--window", window,
                        "--start-sample", 13, "--end-sample", 13 + count,
                        "--reference-start", 1536 - count)
                settings = () if requested is None else ("--max-lag", requested)
                plan = json.loads(self.invoke(*args, "--inspect"))
                self.assertEqual(plan["csv"]["comparison_frame_rows"], 1)
                row, = rows(self.export((KEY,), *args, *settings)[KEY])
                self.assertEqual((int(row["valid_samples"]), int(row["max_lag"])), (count, expected))
                self.assertEqual(float(row["time_s"]), (13 + window / 2) / 8192)
                self.assertEqual(float(row["reference_time_s"]), (1536 - count + window / 2) / 8192)

    def test_spectral_controls_do_not_filter_frame_measurements(self):
        args = (*CROP, "--window", 128, "--hop", 37, "--channel", "FL",
                *self.ref, "--reference-channel", "FC", "--reference-start", 881)
        base = self.export((KEY,), *args, "--fft", 128)
        options = ("--fft", 1024, "--min-hz", 2048, "--max-hz", 2048, "--top", 1,
                   "--floor-db", -1, "--display-floor-db", -45, "--ceiling-db", -8,
                   "--reassign-image", "--max-width", 3, "--max-height", 1)
        cropped = self.export((KEY, "compare", "png"), *args, *options)
        self.assertEqual(len(rows(cropped["compare"])), 1)
        self.assertEqual(cropped[KEY], base[KEY])
        self.assertEqual(len(rows(cropped[KEY])), 15)

    def test_all_peers_and_shared_lag_control(self):
        controls = (*GRID, *CROP, *self.ref, "--reference-start", 881, "--reference-channel", "fc",
                    "--channel", "side", "--pair", "fr,fl", "--max-lag", 9)
        analysis = (*controls, "--phase", "--refine", "--reassign", "--reassign-image",
                    "--noise-file", self.room, "--noise-channel", "fr", "--noise-range", "710:960",
                    "--noise-estimator", "robust", "--fundamental-hz", 256, "--overlay-tracks", 2,
                    "--mark-events", "--mark-onsets", "--mark-cues", "--embed-cues", "notes",
                    "--log-frequency", "--max-width", 7, "--max-height", 16)
        self.assertEqual(len(set(PEERS)), 36)
        old, summary = self.export(PEERS, *analysis, summary=True)
        new, report = self.export((*PEERS, KEY), *analysis, summary=True)
        self.assertEqual(report, summary)
        for name, data in old.items():
            self.assertEqual(new[name], data, name)
        self.assertEqual(new[KEY], self.export((KEY,), *controls)[KEY])
        for name in ("delay", KEY):
            self.assertEqual([int(row["max_lag"]) for row in rows(new[name])], [9] * 15)

    def test_float_and_integer_routes_match_and_inspection_skips_decoding(self):
        args = (*MAIN, *self.ref, "--reference-channel", "side")
        self.reference.write_bytes(recording())
        baseline = self.export((KEY,), *args)
        for target, reference in ((32, 16), (16, 64), (64, 32)):
            self.source.write_bytes(recording(bits=target))
            self.reference.write_bytes(recording(bits=reference))
            self.invoke(*args, *self.frame_output, "--force", code=1)
            self.assertEqual(self.export((KEY,), *args, "--allow-float"), baseline)
        self.reference.write_bytes(recording(channels=3, bits=32, count=1536, wide=True, bad=(943, 3)))
        shifted = (*MAIN, *self.ref, "--reference-start", 881, "--reference-channel", 1, "--allow-float")
        self.invoke(*shifted, "--inspect")
        error = self.invoke(*shifted, *self.frame_output, "--force", "--png", "new.png", "--summary", code=1)
        self.assertIn("sample 943", error)
        self.assertIn("channel 3", error)

    def test_controls_and_dependencies(self):
        help_text = subprocess.check_output([BINARY, "--help"], text=True, timeout=10)
        self.assertIn(FLAG, help_text)
        self.assertIn("--max-lag", help_text)
        for options in (
            (FLAG, "new"), (*self.ref, FLAG), (*self.ref, FLAG, ""), (*self.ref, FLAG, "a", FLAG, "b"),
            (*self.ref, "--inspect", FLAG, "new"), (*self.ref, "--inspect", "--max-lag", 3),
            (*self.ref, "--compare", "new", "--max-lag", 3),
            (*self.ref, FLAG, "new", "--reference-start", 882),
            (*self.ref, FLAG, "new", "--reference-channel", "mid"),
            (*self.ref, FLAG, "new", "--max-lag", 1, "--max-lag", 2),
        ):
            with self.subTest(options=options):
                self.invoke(*MAIN, *options, code=2)
        for limit in (0, -1, 65, 128, "2.5", "3e0", 1 << 64):
            self.invoke(*MAIN, *self.ref, *self.frame_output, "--max-lag", limit, "--force", code=2)
        self.reference.write_bytes(recording(rate=8000))
        self.invoke(*MAIN, *self.ref, *self.frame_output, "--force", code=2)

    def test_group_errors_and_aliases_preserve_previous_files(self):
        args = (*MAIN, *self.ref)
        self.invoke(*args, *self.frame_output, "--compare", "new", code=1)
        for other in ("compare", "delay", "features"):
            self.invoke(*args, *self.frame_output, "--" + other, "./" + self.target.name, "--force", code=1)
        for original in (self.source, self.reference):
            self.invoke(*args, FLAG, original, "--compare", self.target, "--force", "--summary", code=1)
        self.invoke(*args, *self.frame_output, "--delay", "absent/new", "--force", code=1)
        self.invoke(*args, *self.frame_output, "--quiet", "--force")
        self.assertEqual(self.target.read_text().splitlines()[0], HEADER)
        try:
            os.link(self.reference, self.root / "alias")
        except (OSError, NotImplementedError) as error:
            self.skipTest(f"hard links unavailable: {error}")
        self.invoke(*args, FLAG, "alias", "--force", code=1)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
