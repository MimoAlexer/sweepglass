"""NPZ archive integration and publication tests using only the standard library."""

import ast
import io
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
import zipfile

try:
    import resource
except ImportError:
    resource = None


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
FLAG = "--npz"
MEMBERS = {"spectrum.npy", "start_sample.npy", "time_s.npy", "bin.npy",
           "frequency_hz.npy", "metadata.npy"}
GRID = ("--fft", 512, "--window", 256, "--hop", 95)
CROP = ("--start-sample", 103, "--end-sample", 1690)
ROUTE = ("--channel", "fl", "--min-hz", 256, "--max-hz", 2048)
MAIN = (*GRID, *CROP, *ROUTE, "--floor-db", -20)
PEERS = ("png", "plot", "peaks", "tracks", "features", "spectrum", "psd", "pitch",
         "events", "labels", "stereo", "coherence", "channel-stats", "waveform",
         "envelope", "delay", "bands", "band-plot", "flux", "onsets", "onset-labels",
         "harmonics", "notes", "note-labels", "midi", "cues", "audio", "aligned-audio",
         "noise-profile", "band-audio", "residual-audio", "float-audio", "matrix", "complex-matrix")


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


class NpzCliTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="private_K17 ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / 'session_Q92 "sample".wav'
        self.target = self.root / "result_X16.npz"
        self.source.write_bytes(recording())

    def snapshot(self):
        state = {}
        for path in self.root.iterdir():
            stat = path.stat()
            data = path.read_bytes()
            state[path.name] = stat.st_ino, stat.st_size, stat.st_mtime_ns, data
        return state

    def invoke(self, *args, code=0, prefix=(), source=None):
        before = self.snapshot() if code or "--inspect" in args else None
        cmd = [*prefix, BINARY, source or self.source, *args]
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

    def unpack(self, raw):
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            self.assertEqual(len(archive.infolist()), len(MEMBERS))
            self.assertEqual(set(archive.namelist()), MEMBERS)
            self.assertIsNone(archive.testzip())
            members = {}
            for info in archive.infolist():
                self.assertEqual(info.compress_type, zipfile.ZIP_DEFLATED)
                self.assertFalse(info.flag_bits & 1)
                data = archive.read(info)
                self.assertEqual(data[:8], b"\x93NUMPY\x01\x00")
                members[info.filename] = data
        for data in (raw, *members.values()):
            for token in (b"private_K17", b"session_Q92", b"result_X16", b"room_Z14", b".sweepglass-"):
                self.assertNotIn(token, data)
        return members

    def check_metadata(self, members, plan, label):
        info = members["metadata.npy"]
        self.assertEqual(struct.unpack_from("<H", info, 8)[0], 118)
        header = ast.literal_eval(info[10:128].decode("ascii"))
        self.assertEqual(header, {"descr": "|u1", "fortran_order": False, "shape": (len(info) - 128,)})
        metadata = json.loads(info[128:].decode("utf-8"))
        expected = {"version": plan["version"], "sample_rate_hz": plan["input"]["sample_rate_hz"],
                    "channel": label, "normalization": "one_sided_peak_amplitude"}
        for section, names in (
            ("stft", ("window", "fft", "window_samples", "hop", "frames", "bins")),
            ("selection", ("start_sample", "end_sample_exclusive", "first_bin", "last_bin")),
        ):
            expected.update((key, plan[section][key]) for key in names)
        for key, value in expected.items():
            self.assertEqual(metadata[key], value, key)

    def test_deterministic_across_paths_and_control_modes(self):
        plan = json.loads(self.invoke("--inspect", *MAIN))
        self.assertNotIn("npz", plan)
        self.assertNotIn("npz", plan["matrices"])
        status = self.invoke(*MAIN, FLAG, self.target)
        self.assertIn(self.target.name, status)
        original = self.target.read_bytes()
        entries = self.unpack(original)
        self.check_metadata(entries, plan, "FL")
        # Change both the filename and source mtime, without changing audio.
        duplicate = self.root / "room_Z14.wav"
        duplicate.write_bytes(self.source.read_bytes())
        os.utime(duplicate, (1000000000, 1000000000))
        self.invoke(FLAG, "second", *MAIN, "--quiet", source=duplicate)
        self.assertEqual((self.root / "second").read_bytes(), original)
        self.invoke(FLAG, self.target, "--force", *MAIN, "--summary")
        self.assertEqual(self.target.read_bytes(), original)
        for matrix in ("matrix", "complex-matrix"):
            both = self.export(("npz", matrix), *MAIN)
            self.assertEqual(both["npz"], original)
            if matrix == "complex-matrix":
                self.assertEqual(entries["spectrum.npy"], both[matrix])

    def test_named_pair_singleton_and_large_rows(self):
        for label, args in (
            ("side (FR,FL)", (*GRID, *CROP, "--channel", "side", "--pair", "fr,fl")),
            ("mix", (*GRID, "--start-sample", 9, "--end-sample", 10, "--max-hz", 0)),
            ("2", ("--fft", 16384, "--window", 128, "--hop", 128, "--channel", 2,
                   "--end-sample", 256)),
        ):
            with self.subTest(label=label):
                plan = json.loads(self.invoke("--inspect", *args))
                outputs = self.export(("npz", "complex-matrix"), *args)
                entries = self.unpack(outputs["npz"])
                self.check_metadata(entries, plan, label)
                self.assertEqual(entries["spectrum.npy"], outputs["complex-matrix"])
                self.assertEqual(len(entries["spectrum.npy"]), plan["matrices"]["complex"]["file_bytes"])

    def test_peer_files_and_json_stay_byte_identical(self):
        self.assertEqual(len(set(PEERS)), 34)
        room = self.root / "room_Z14.wav"
        room.write_bytes(recording())
        args = (*MAIN, "--phase", "--refine", "--reassign", "--reassign-image",
                "--prominence-db", 1, "--noise-file", room, "--noise-channel", "fr",
                "--noise-range", "1907:2835", "--noise-estimator", "robust",
                "--fundamental-hz", 256, "--overlay-tracks", 2, "--embed-cues", "notes",
                "--mark-events", "--mark-onsets", "--mark-cues", "--columns", 21,
                "--log-frequency", "--max-width", 7, "--max-height", 16)
        previous, summary = self.export(PEERS, *args, summary=True)
        together, measured = self.export((*PEERS, "npz"), *args, summary=True)
        self.assertEqual(measured, summary)
        self.assertTrue(json.loads(measured)["peaks"])
        for name in PEERS:
            self.assertEqual(together[name], previous[name], name)
        members = self.unpack(together["npz"])
        self.assertEqual(members["spectrum.npy"], previous["complex-matrix"])
        self.assertEqual(self.export(("npz",), *MAIN)["npz"], together["npz"])

    def test_dependencies_and_output_aliases_preserve_files(self):
        self.assertIn(FLAG, subprocess.check_output([BINARY, "--help"], text=True, timeout=10))
        self.target.write_bytes(b"prior archive")
        for flags in (
            (FLAG,), (FLAG, ""), (FLAG, "a", FLAG, "b"), (FLAG, "a", "--inspect"),
            (FLAG, "a", "--max-width", 7), (FLAG, "a", "--phase"),
            (FLAG, "a", "--reassign"), (FLAG, "a", "--summary", "--quiet"),
            (FLAG, "a", "--reassign-image"), (FLAG, "a", "--noise-range", "0:2048"),
        ):
            with self.subTest(flags=flags):
                self.invoke(*flags, code=2)
        self.invoke(FLAG, self.target, "--matrix", "new", code=1)
        self.invoke(FLAG, self.source, "--force", "--summary", code=1)
        self.invoke(FLAG, self.target, "--spectrum", "missing/new", "--force", code=1)
        for name in ("complex-matrix", "matrix", "spectrum", "audio", "png"):
            self.invoke(FLAG, self.target, "--" + name, "./" + self.target.name, "--force", code=1)
        room = self.root / "room_Z14.wav"
        room.write_bytes(recording())
        self.invoke(*GRID, "--noise-file", room, "--noise-profile", "new.csv", "--force",
                    FLAG, room, code=1)
        try:
            os.link(self.target, self.root / "alias")
        except (OSError, NotImplementedError) as error:
            self.skipTest(f"hard links unavailable: {error}")
        self.invoke(FLAG, self.target, "--complex-matrix", "alias", "--force", code=1)

    def test_invalid_samples_do_not_publish_partial_archives(self):
        self.source.write_bytes(recording(bad_tail=True))
        # Tail does not belong to a frame. A summary must read it anyway.
        self.invoke(*MAIN, FLAG, self.target, "--quiet")
        self.unpack(self.target.read_bytes())
        group = (FLAG, self.target, "--force", "--complex-matrix", "companion.npy")
        error = self.invoke(*MAIN, *group, "--summary", code=1)
        self.assertIn("sample 1689", error)
        error = self.invoke(*GRID, *group, "--start-sample", 1600, "--quiet", code=1)
        self.assertIn("sample 1689", error)

    @unittest.skipUnless(hasattr(resource, "RLIMIT_FSIZE") and hasattr(signal, "SIGXFSZ"),
                         "requires POSIX file size limits")
    def test_payload_and_final_directory_short_writes_preserve_originals(self):
        # Apply a file budget to the disposable child only. The second
        # budget leaves the final byte of the ZIP end record unwritable.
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
        peer = self.root / "prior.csv"
        options = (*MAIN, FLAG, self.target, "--cues", peer, "--summary", "--force")
        self.invoke(*options)
        size = self.target.stat().st_size
        self.assertGreater(size, 1024)
        self.assertLess(peer.stat().st_size, 512)
        self.target.write_bytes(b"old archive")
        peer.write_bytes(b"old table")
        for limit in (512, size - 1):
            with self.subTest(limit=limit):
                prefix = (sys.executable, "-B", "-c", launcher, limit)
                self.invoke(*options, prefix=prefix, code=1)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
