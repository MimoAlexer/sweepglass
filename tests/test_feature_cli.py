"""Portable CLI checks for the feature archive using zipfile and struct."""

import ast
import csv
import io
import json
import math
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
import zipfile


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
NAME, FLAG, RADIUS = "features-npz", "--features-npz", "--delta-radius"
BANDS, NCOEFF, FLOOR = "--mel-bands", "--mfcc-count", "--mfcc-floor-db"
START, COUNT, RATE = 17, 3307, 8192
PEERS = ("png", "plot", "peaks", "tracks", "features", "spectrum", "psd", "pitch",
         "events", "labels", "stereo", "coherence", "channel-stats", "waveform",
         "envelope", "delay", "bands", "band-plot", "flux", "onsets", "onset-labels",
         "harmonics", "notes", "note-labels", "midi", "cues", "audio", "aligned-audio",
         "noise-profile", "band-audio", "residual-audio", "float-audio", "matrix", "complex-matrix", "npz",
         "compare", "compare-frames", "pair-audio", "difference-audio", "compare-summary",
         "error-ranges", "error-labels", "loudness", "loudness-history", "loudness-plot", "true-peaks",
         "normalized-audio", "mel", "mfcc", "mel-png", "mel-plot", "mfcc-deltas")


def recording(broken=False):
    tag, stride, bits = (3, 8, 32) if broken else (1, 4, 16)
    fmt = struct.pack("<HHIIHH", tag, 2, RATE, RATE * stride, stride, bits)
    data = bytearray()
    for i in range(-START, COUNT):
        left = (0, 4096, 8192, 4096, 0, -4096, -8192, -4096)[i % 8]
        left += (i * 73 % 301) - 150
        left //= (1, 8, 2, 4, 1, 3)[(i // 256) % 6]
        # The second input channel is silent unless testing late rejection.
        if broken:
            right = float("nan") if i == 3199 else 0
            data.extend(struct.pack("<ff", left / 32768, right))
        else:
            data.extend(struct.pack("<hh", left, 0))
    body = b"WAVEfmt " + struct.pack("<I", len(fmt)) + fmt + struct.pack("<4sI", b"data", len(data)) + data
    return b"RIFF" + struct.pack("<I", len(body)) + body


class FeatureArchiveCliTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="private_archive_S39 ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "input_M47.wav"
        self.source.write_bytes(recording())
        self.path = self.root / "features R26.npz"
        self.grid = ("--start-sample", START, "--fft", 256, "--hop", 128)

    def snapshot(self):
        return {p.name: (p.stat().st_ino, p.stat().st_mtime_ns,
                         sorted(item.name for item in p.iterdir()) if p.is_dir() else p.read_bytes())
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
        data = json.loads(self.invoke(*self.grid, *args, "--inspect"))
        self.assertEqual(self.snapshot(), before)
        return data

    def decode(self, data, shape):
        expected = {"metadata", "lower_hz", "center_hz", "upper_hz", "bins",
                    "features", "start_sample", "time_s"}
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            self.assertEqual(len(archive.namelist()), len(expected))
            self.assertEqual(set(archive.namelist()), {key + ".npy" for key in expected})
            self.assertIsNone(archive.testzip())
            members = {key: archive.read(key + ".npy") for key in expected}
        for content in (data, *members.values()):
            for marker in (b"private_archive_S39", b"input_M47", b"features R26", b".sweepglass-"):
                self.assertNotIn(marker, content)
        decoded = {}
        for key, content in members.items():
            self.assertEqual(content[:8], b"\x93NUMPY\x01\x00")
            self.assertEqual(struct.unpack_from("<H", content, 8)[0], 118)
            header = ast.literal_eval(content[10:128].decode("ascii"))
            self.assertIs(header["fortran_order"], False)
            body = content[128:]
            if key == "metadata":
                self.assertEqual((header["descr"], header["shape"]), ("|u1", (len(body),)))
                decoded[key] = json.loads(body.decode("utf-8"))
            elif key == "features":
                self.assertEqual((header["descr"], header["shape"]), ("<f8", shape))
                decoded[key] = list(struct.iter_unpack(f"<{shape[1]}d", body))
                self.assertEqual(len(decoded[key]), shape[0])
            else:
                count, = header["shape"]
                fmt = {"<f8": "d", "<u8": "Q", "<u4": "I", "<i8": "q", "<i4": "i"}[header["descr"]]
                decoded[key] = struct.unpack(f"<{count}{fmt}", body)
        return decoded

    def test_plan_defaults_wide_and_short_selection(self):
        options = (((), 40, 13), ((BANDS, 1), 1, 1),
                   ((BANDS, 256, NCOEFF, 256, FLOOR, -240, RADIUS, 16,
                     "--end-sample", START + 19), 256, 256))
        for args, bands, count in options:
            plan = self.plan(*args)
            n, width = plan["stft"]["frames"], bands + 3 * count
            self.assertEqual(plan["feature_matrix"],
                             dict(rows=n, columns=width, dtype="<f8", fits_limits=True,
                                  file_bytes=128 + 8 * n * width))
            _, only = self.export((NAME,), *self.grid, *args, "--quiet")
            values = self.decode(only[NAME], (n, width))
            self.assertEqual(values["metadata"]["mel_bands"], bands)
            self.assertEqual(values["metadata"]["mfcc_count"], count)
            if n == 1:
                self.assertTrue(all(v == 0 for v in values["features"][0][bands + count:]))
        one_bin = self.plan("--max-hz", 0)
        self.assertEqual(one_bin["feature_matrix"], dict(rows=one_bin["stft"]["frames"],
                         columns=79, dtype="<f8", fits_limits=False, file_bytes=None))

    def test_standalone_archive_agrees_with_csv_rows_and_metadata(self):
        options = (BANDS, 7, NCOEFF, 4, FLOOR, -79.5, RADIUS, 16,
                   "--min-hz", 128, "--max-hz", 2816, "--channel", 1)
        args = (*self.grid, *options)
        self.assertIn(self.path.name.encode(), self.invoke(*args, FLAG, self.path))
        raw = self.path.read_bytes()
        plan = self.plan(*options)
        n = plan["stft"]["frames"]
        decoded = self.decode(raw, (n, 19))
        info = decoded["metadata"]
        for key in ("fft", "window", "window_samples", "hop", "frames", "bins"):
            self.assertEqual(info[key], plan["stft"][key])
        for key in ("start_sample", "end_sample_exclusive", "first_bin", "last_bin"):
            self.assertEqual(info[key], plan["selection"][key])
        self.assertEqual((info["version"], info["sample_rate_hz"], info["channel"]),
                         (plan["version"], RATE, "1"))
        self.assertEqual((info["mel_bands"], info["mfcc_count"], info["mfcc_floor_db"],
                          info["delta_radius"]), (7, 4, -79.5, 16))
        self.assertEqual(info["column_ranges"], {"mel_power": [0, 7], "mfcc": [7, 11],
                                                 "delta": [11, 15], "acceleration": [15, 19]})
        _, files = self.export((NAME, "mel", "mfcc", "mfcc-deltas"), *args, "--quiet")
        self.assertEqual(files[NAME], raw)
        mel = list(csv.DictReader(files["mel"].decode().splitlines()))
        mfcc, derivatives = (list(csv.reader(files[key].decode().splitlines()))[1:]
                             for key in ("mfcc", "mfcc-deltas"))
        self.assertEqual(decoded["start_sample"], tuple(int(row[1]) for row in mfcc))
        for key in ("lower_hz", "center_hz", "upper_hz", "bins"):
            self.assertEqual(len(decoded[key]), 7)
            for j in range(7):
                self.assertAlmostEqual(decoded[key][j], float(mel[j][key]), places=8)
        for i, values in enumerate(decoded["features"]):
            self.assertAlmostEqual(decoded["time_s"][i], float(mfcc[i][2]), places=10)
            row = [m["power"] for m in mel[7 * i:7 * i + 7]] + mfcc[i][3:] + derivatives[i][3:]
            self.assertEqual(len(row), len(values))
            for j, (actual, expected) in enumerate(zip(values, row)):
                self.assertTrue(math.isclose(actual, float(expected), rel_tol=1e-11, abs_tol=1e-15),
                                (i, j, actual, expected))

    def test_combined_export_keeps_spectral_npz_and_all_prior_files(self):
        reference = self.root / "reference.wav"
        reference.write_bytes(recording())
        args = (*self.grid, "--channel", "side", "--pair", "1,2", "--summary",
                "--loudness-mode", "program", "--loudness-range", "--target-lufs", -23,
                "--noise-range", "0:256", "--reference", reference, "--reference-channel", 2,
                "--check-error", .001, "--error-gap", 2, "--embed-cues", "errors", "--mark-errors",
                "--max-width", 4, "--max-height", 8, "--columns", 16, "--fundamental-hz", 256,
                "--refine", "--phase", "--reassign", "--log-frequency", "--floor-db", -20, BANDS, 19, NCOEFF, 17, FLOOR, -83.5, RADIUS, 3)
        first, plain = self.export(PEERS, *args, code=3)
        second, combined = self.export((*PEERS, NAME), *args, code=3)
        self.assertEqual(second, first)
        for name, data in plain.items():
            self.assertEqual(combined[name], data, name)
        _, solo = self.export((NAME,), *self.grid, "--channel", "side", "--pair", "1,2",
                              BANDS, 19, NCOEFF, 17, FLOOR, -83.5, RADIUS, 3, "--quiet")
        self.assertEqual(combined[NAME], solo[NAME])
        self.assertNotEqual(combined[NAME], combined["npz"])

    def test_bad_options_and_conflicting_archives_do_not_publish(self):
        self.assertIn(FLAG, subprocess.check_output([BINARY, "--help"], text=True, timeout=10))
        for args in ((), ("",), ("new", FLAG, "other"), ("new", "--inspect"),
                     ("new", "--max-hz", 0), ("new", NCOEFF, 4, BANDS, 3),
                     ("new", RADIUS, 0), ("new", RADIUS, 17), ("new", FLOOR, 1),
                     ("new", BANDS, 257), ("new", "--phase"), ("new", "--reassign")):
            self.invoke(FLAG, *args, code=2)
        self.path.write_bytes(b"old archive")
        self.invoke(FLAG, self.path, "--npz", "new", "--summary", code=1)
        self.invoke(FLAG, self.source, "--force", code=1)
        for option in ("--npz", "--features", "--mfcc-deltas", "--matrix"):
            self.invoke(FLAG, self.path, option, "./" + self.path.name, "--force", code=1)
        closed = self.root / "closed"
        closed.mkdir(mode=0o500)
        self.invoke(FLAG, closed, "--force", code=1)
        self.invoke(FLAG, self.path, "--summary", "--force", "--mel", "missing/peer", code=1)

    def test_last_bad_frame_preserves_both_archives_and_held_rows(self):
        self.source.write_bytes(recording(broken=True))
        self.path.write_bytes(b"old features")
        (self.root / "spectrum").write_bytes(b"old spectrum")
        args = (*self.grid, "--allow-float", "--channel", 1, FLAG, self.path, "--force")
        for radius in (1, 16):
            problem = self.invoke(*args, RADIUS, radius, "--npz", "spectrum", "--mfcc", "fresh", code=1)
            self.assertIn(f"sample {START + 3199}", problem)
        self.invoke(*args, "--end-sample", START + 3199, "--quiet")
        self.decode(self.path.read_bytes(), (23, 79))


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
