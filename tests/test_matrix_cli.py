"""Integration checks for standalone and simultaneous NPY matrix exports."""

import ast
import json
import math
import os
from pathlib import Path
import signal
import struct
import subprocess
import sys
import tempfile
import unittest

try:
    import resource
except ImportError:
    resource = None


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
KINDS = {"matrix": ("amplitude", "<f8", 8), "complex-matrix": ("complex", "<c16", 16)}
GRID = ("--fft", 512, "--window", 256, "--hop", 95)
CROP = ("--start-sample", 103, "--end-sample", 1690)
ROUTE = ("--channel", "fl", "--min-hz", 256, "--max-hz", 2048)
MAIN = (*GRID, *CROP, *ROUTE, "--floor-db", -20)
PEERS = ("png", "plot", "peaks", "tracks", "features", "spectrum", "psd", "pitch",
         "events", "labels", "stereo", "coherence", "channel-stats", "waveform",
         "envelope", "delay", "bands", "band-plot", "flux", "onsets", "onset-labels",
         "harmonics", "notes", "note-labels", "midi", "cues", "audio", "aligned-audio",
         "noise-profile", "band-audio", "residual-audio", "float-audio")


def recording(*, bad_tail=False, silent=False):
    # The last selected sample falls outside all complete windows.
    fmt = struct.pack("<HHIIHHHHI", 0xfffe, 2, 8192, 32768, 4, 16, 22, 12, 3)
    fmt += bytes.fromhex("01000000 0000 1000 8000 00aa00389b71")
    data = bytearray()
    for i in range(3200):
        t = math.tau * i / 8192
        left = 660 * math.sin(512 * t)
        right = 0
        if i < 1907:
            left += 500 * math.cos(1536 * t) + ((i * 47 + i * i) % 23) - 11
            right = 410 * math.sin(768 * t)
        if i == 1689:
            left = -2048
        if silent:
            left = right = 0
        pad = int(bad_tail and i == 1689)
        data.extend(struct.pack("<hh", (round(left) << 4) | pad, round(right) << 4))
    body = b"WAVEfmt " + struct.pack("<I", len(fmt)) + fmt
    body += b"data" + struct.pack("<I", len(data)) + data
    return b"RIFF" + struct.pack("<I", len(body)) + body


class MatrixCliTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="matrix exports ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "microphone.wav"
        self.source.write_bytes(recording())

    def snapshot(self):
        state = {}
        for path in self.root.iterdir():
            stat = path.stat()
            data = path.read_bytes()
            state[path.name] = stat.st_ino, stat.st_size, stat.st_mtime_ns, data
        return state

    def invoke(self, *args, code=0, prefix=()):
        before = self.snapshot() if code or "--inspect" in args else None
        cmd = [*prefix, BINARY, self.source, *args]
        p = subprocess.run(list(map(str, cmd)), cwd=self.root, capture_output=True,
                           text=True, timeout=20)
        if prefix and p.returncode == 77:
            self.skipTest("child process file limits unavailable")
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

    def export(self, names, *args, summary=False):
        with tempfile.TemporaryDirectory(dir=self.root) as folder:
            paths = {name: Path(folder) / name for name in names}
            flags = [item for name, path in paths.items() for item in ("--" + name, path)]
            text = self.invoke(*args, *flags, "--summary" if summary else "--quiet")
            self.assertEqual(set(Path(folder).iterdir()), set(paths.values()))
            data = {name: path.read_bytes() for name, path in paths.items()}
            return (data, text) if summary else data

    def plan(self, shape, *args):
        info = json.loads(self.invoke(*args, "--inspect"))
        frames, bins = shape
        self.assertEqual((info["stft"]["frames"], info["stft"]["bins"]), shape)
        expected = {"rows": frames, "columns": bins}
        for key, dtype, size in KINDS.values():
            expected[key] = {"dtype": dtype, "fits_limits": True, "file_bytes": 128 + frames * bins * size}
        self.assertEqual(info["matrices"], expected)
        return info

    def test_individual_and_combined_files_hold_the_entire_selected_grid(self):
        for shape, args in (
            ((15, 113), MAIN),
            ((1, 257), (*GRID, "--start-sample", 299, "--end-sample", 347)),
            ((1, 1), (*GRID, "--end-sample", 1, "--max-hz", 0)),
            ((15, 1), (*GRID, *CROP, "--min-hz", 4096, "--max-hz", 4096)),
        ):
            with self.subTest(shape=shape):
                info = self.plan(shape, *args)
                files = self.export(KINDS, *args)
                for name, (key, dtype, _) in KINDS.items():
                    single = self.export((name,), *args)
                    raw = files[name]
                    self.assertEqual(single[name], raw)
                    self.assertEqual(len(raw), info["matrices"][key]["file_bytes"])
                    self.assertEqual(raw[:10], b"\x93NUMPY\x01\x00\x76\x00")
                    self.assertEqual(raw[127:128], b"\n")
                    self.assertEqual(ast.literal_eval(raw[10:128].decode("ascii")),
                                     {"descr": dtype, "fortran_order": False, "shape": shape})
                amplitudes = struct.iter_unpack("<d", files["matrix"][128:])
                pairs = struct.iter_unpack("<dd", files["complex-matrix"][128:])
                for (amplitude,), (real, imag) in zip(amplitudes, pairs):
                    self.assertAlmostEqual(amplitude, math.hypot(real, imag), delta=2e-14)

    def test_inspect_reports_wide_sizes_even_when_image_exceeds_limits(self):
        # A 32 KiB mono WAV can describe multi-GiB exports with dense hops
        # and FFT padding. Only ask for a plan, never write the matrices.
        samples = 32768
        fmt = struct.pack("<4sIHHIIHH", b"fmt ", 16, 1, 1, 8192, 8192, 1, 8)
        body = b"WAVE" + fmt + struct.pack("<4sI", b"data", samples) + bytes([128]) * samples
        self.source.write_bytes(b"RIFF" + struct.pack("<I", len(body)) + body)
        args = ("--fft", 65536, "--window", 16, "--hop", 1)
        shape = (samples - 15, 32769)
        info = self.plan(shape, *args)
        self.assertFalse(info["image"]["fits_limits"])
        self.assertGreater(info["matrices"]["amplitude"]["file_bytes"], 1 << 32)
        smaller = self.plan(shape, *args, "--max-width", 5, "--max-height", 2, "--log-frequency")
        self.assertTrue(smaller["image"]["fits_limits"])
        self.assertEqual(smaller["matrices"], info["matrices"])

    def test_all_previous_files_and_json_remain_identical(self):
        args = (*MAIN, "--phase", "--refine", "--reassign", "--reassign-image",
                "--prominence-db", 1, "--noise-range", "1907:2835", "--noise-estimator", "robust",
                "--fundamental-hz", 256, "--overlay-tracks", 2, "--embed-cues", "notes",
                "--mark-events", "--mark-onsets", "--mark-cues", "--columns", 21,
                "--log-frequency", "--max-width", 7, "--max-height", 16)
        self.assertEqual(len(set(PEERS)), 32)
        previous, summary = self.export(PEERS, *args, summary=True)
        combined, measured = self.export((*PEERS, *KINDS), *args, summary=True)
        self.assertEqual(measured, summary)
        self.assertTrue(json.loads(measured)["peaks"])
        for name in PEERS:
            self.assertEqual(combined[name], previous[name], name)
        plain = self.export(KINDS, *GRID, *CROP, "--channel", 1, "--min-hz", 256,
                            "--max-hz", 2048, "--floor-db", -1, "--top", 1)
        for name in KINDS:
            self.assertEqual(combined[name], plain[name], name)

    def test_options_do_not_implicitly_enable_spectral_csv_or_images(self):
        help_text = subprocess.check_output([BINARY, "--help"], text=True, timeout=10)
        for name in KINDS:
            flag = "--" + name
            self.assertIn(flag, help_text)
            for args in ((flag,), (flag, ""), (flag, "x", flag, "y"), (flag, "x", "--inspect"),
                         (flag, "x", "--max-width", 2), (flag, "x", "--noise-range", "0:2048"),
                         (flag, "x", "--reassign-image"), (flag, "x", "--refine")):
                with self.subTest(usage=args):
                    self.invoke(*args, code=2)
            path = self.root / ("export " + name + ".npy")
            summary = self.invoke(*MAIN, flag, path)
            self.assertIn(path.name, summary)
            self.assertEqual(path.read_bytes(), self.export((name,), *MAIN)[name])
        for extra in (("--phase",), ("--reassign",), ("--phase", "--tracks", "t"),
                      ("--summary", "--reassign"), ("--reassign", "--png", "i")):
            self.invoke("--matrix", "a", "--complex-matrix", "c", *extra, code=2)

    def test_invalid_pcm_blocks_selected_frames_but_not_unused_tail(self):
        # The last sample is intentionally malformed. It is outside every
        # complete FFT window, so neither matrix needs to consume it.
        basic = self.export(KINDS, *MAIN)
        self.source.write_bytes(recording(bad_tail=True))
        self.assertEqual(self.export(KINDS, *MAIN), basic)
        prior = self.root / "old.npy"
        prior.write_bytes(b"keep")
        args = ("--matrix", prior, "--complex-matrix", "new", "--force")
        error = self.invoke(*MAIN, *args, "--summary", code=1)
        self.assertIn("sample 1689", error)
        error = self.invoke(*GRID, *args, "--start-sample", 1600, "--channel", 2, "--quiet", code=1)
        self.assertIn("sample 1689", error)
        self.assertIn("channel 1", error)

    def test_no_replacement_conflicts_and_source_aliases(self):
        prior = self.root / "previous.npy"
        prior.write_bytes(b"old array")
        for name in KINDS:
            flag = "--" + name
            self.invoke(flag, prior, "--audio", "out.wav", code=1)
            self.invoke(flag, self.source, "--force", "--summary", code=1)
            self.invoke(flag, prior, "--spectrum", "./previous.npy", "--force", code=1)
            self.invoke(flag, prior, "--png", "missing/image.png", "--force", code=1)
        self.invoke("--matrix", "new", "--complex-matrix", "./new", "--force", code=1)
        self.invoke("--matrix", prior, "--complex-matrix", "./previous.npy", "--force", code=1)
        self.invoke(*MAIN, "--matrix", prior, "--force", "--quiet")
        self.assertTrue(prior.read_bytes().startswith(b"\x93NUMPY"))
        alias = self.root / "other.npy"
        try:
            os.link(prior, alias)
        except (OSError, NotImplementedError) as error:
            self.skipTest(f"hard links unavailable: {error}")
        self.invoke("--matrix", prior, "--complex-matrix", alias, "--force", code=1)

    @unittest.skipUnless(hasattr(resource, "RLIMIT_FSIZE") and hasattr(signal, "SIGXFSZ"),
                         "requires POSIX file size limits")
    def test_short_complex_output_never_publishes_the_smaller_amplitude_file(self):
        # Constrain only the spawned CLI. The amplitude file fits, but the
        # complex matrix is exactly one byte over the child file-size limit.
        launcher = """
import os, resource, signal, sys
try:
    n = int(sys.argv[1])
    signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
    resource.setrlimit(resource.RLIMIT_FSIZE, (n, n))
except (ValueError, OSError):
    sys.exit(77)
os.execv(sys.argv[2], sys.argv[2:])
"""
        for name in KINDS:
            (self.root / name).write_bytes(b"original " + name.encode())
        limit = 128 + 15 * 113 * 16 - 1
        self.invoke(*MAIN, "--summary", "--matrix", "matrix", "--complex-matrix", "complex-matrix",
                    "--force", code=1, prefix=(sys.executable, "-B", "-c", launcher, limit))


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
