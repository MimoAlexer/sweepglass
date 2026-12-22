"""Exercise POSIX file publication and failures through the actual executable."""

from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import random
import signal
import subprocess
import sys
import tempfile
from threading import Barrier
import unittest
import wave

try:
    import resource
except ImportError:
    resource = None


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
CAN_LIMIT_FILES = hasattr(resource, "RLIMIT_FSIZE") and hasattr(signal, "SIGXFSZ")

# Change only the spawned process. Ignoring SIGXFSZ lets the program observe
# the short write and handle EFBIG instead of being terminated by the kernel.
LIMITED_EXEC = """
import os, resource, signal, sys
limit = int(sys.argv[1])
try:
    signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
    resource.setrlimit(resource.RLIMIT_FSIZE, (limit, limit))
except (OSError, ValueError) as error:
    print(error, file=sys.stderr)
    sys.exit(77)
os.execv(sys.argv[2], sys.argv[2:])
"""


@unittest.skipUnless(os.name == "posix", "requires POSIX file operations")
class FileTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="sweepglass files ")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.work = self.root / "files"
        self.work.mkdir()
        self.source = self.work / "clip.wav"
        self.image = self.work / "plot.png"
        self.peaks = self.work / "peaks.csv"
        self.bins = self.work / "bins.csv"
        self.write_wave(2048)

    def write_wave(self, count):
        with wave.open(str(self.source), "wb") as stream:
            stream.setnchannels(1)
            stream.setsampwidth(1)
            stream.setframerate(8192)
            stream.writeframes(random.Random(735).randbytes(count))

    def snapshot(self):
        # Check that originals weren't replaced, and temporary files are gone.
        return {p.name: (p.stat().st_ino, p.read_bytes()) for p in self.work.iterdir()}

    def launch(self, *args, limit=None):
        command = [str(BINARY), str(self.source), "--quiet", *map(str, args)]
        if limit is not None:
            command = [sys.executable, "-B", "-c", LIMITED_EXEC, str(limit), *command]
        return subprocess.run(command, cwd=self.work, capture_output=True, timeout=30)

    def check(self, *args, code=0, limit=None):
        result = self.launch(*args, limit=limit)
        if limit is not None and result.returncode == 77:
            self.skipTest(f"file size limits unavailable: {result.stderr!r}")
        self.assertEqual(result.returncode, code, f"{result.args!r}: {result.stderr!r}")
        self.assertEqual(result.stdout, b"")
        self.assertEqual(bool(result.stderr), bool(code), result.stderr)
        if code:
            self.assertIn(b"sweepglass:", result.stderr)
        return result

    def hardlink(self, source, target):
        try:
            os.link(source, target)
        except (OSError, NotImplementedError) as error:
            self.skipTest(f"hard links unavailable: {error}")

    @unittest.skipUnless(CAN_LIMIT_FILES, "requires RLIMIT_FSIZE and SIGXFSZ")
    def test_final_csv_short_by_one_byte_keeps_all_originals(self):
        self.write_wave(32)
        args = ("--fft", 32, "--top", 1, "--png", self.image, "--peaks", self.peaks,
                "--spectrum", self.bins, "--force")
        self.check(*args)
        # Even a buffered failure at close of the last file must precede
        # publication of the two already completed outputs.
        limit = self.bins.stat().st_size - 1
        self.assertLess(self.image.stat().st_size, limit)
        self.assertLess(self.peaks.stat().st_size, limit)
        for path in (self.image, self.peaks, self.bins):
            path.write_bytes(b"keep " + path.name.encode())
        before = self.snapshot()
        self.check(*args, code=1, limit=limit)
        self.assertEqual(self.snapshot(), before)

    @unittest.skipUnless(CAN_LIMIT_FILES, "requires RLIMIT_FSIZE and SIGXFSZ")
    def test_midstream_write_errors_discard_staged_exports(self):
        self.write_wave(32768)
        for flag, path in (("--png", self.image), ("--peaks", self.peaks)):
            with self.subTest(output=flag):
                args = ("--fft", 256, "--hop", 256, "--force", flag, path)
                self.check(*args)
                self.assertGreater(path.stat().st_size, 512)
                path.write_bytes(b"preserve this file")
                before = self.snapshot()
                failure = self.check(*args, code=1, limit=512)
                self.assertIn(path.name.encode(), failure.stderr)
                self.assertEqual(self.snapshot(), before)

    def test_only_one_competing_export_wins(self):
        # No-overwrite publication requires hard-link support at the destination.
        self.hardlink(self.source, self.peaks)
        self.peaks.unlink()
        self.write_wave(524288)
        floors = (-50, -60, -70, -80, -90, -100)
        start = Barrier(len(floors), timeout=20)

        def export(floor):
            start.wait()
            return self.launch("--fft", 256, "--hop", 256, "--floor-db", floor,
                               "--png", self.image)

        with ThreadPoolExecutor(max_workers=len(floors)) as pool:
            results = list(pool.map(export, floors))
        codes = [r.returncode for r in results]
        self.assertEqual(sorted(codes), [0] + [1] * (len(floors) - 1), results)
        for result in results:
            self.assertEqual(result.stdout, b"")
            self.assertEqual(bool(result.stderr), bool(result.returncode))
            if result.returncode:
                self.assertIn(b"sweepglass:", result.stderr)
        self.assertEqual(set(self.work.iterdir()), {self.source, self.image})
        # Each contender requests different pixels. Verify the entire winning
        # file against a separate run, even if a loser finished later.
        winner = floors[codes.index(0)]
        reference = self.work / "expected.png"
        self.check("--fft", 256, "--hop", 256, "--floor-db", winner, "--png", reference)
        self.assertEqual(self.image.read_bytes(), reference.read_bytes())

    def test_duplicate_new_paths_rejected_before_other_exports(self):
        alternate = Path("..") / "files" / self.peaks.name
        before = self.snapshot()
        for flags in ((), ("--force",)):
            with self.subTest(flags=flags):
                self.check("--png", self.image, "--peaks", self.peaks,
                           "--spectrum", alternate, *flags, code=1)
                self.assertEqual(self.snapshot(), before)

    def test_hardlinked_outputs_rejected_before_replacement(self):
        self.peaks.write_bytes(b"existing CSV")
        self.hardlink(self.peaks, self.bins)
        before = self.snapshot()
        self.check("--force", "--png", self.image, "--peaks", self.peaks,
                   "--spectrum", self.bins, code=1)
        self.assertEqual(self.snapshot(), before)

    def test_symlinked_parent_resolves_new_and_existing_paths(self):
        alias = self.root / "linked directory"
        try:
            alias.symlink_to(self.work, target_is_directory=True)
        except (OSError, NotImplementedError) as error:
            self.skipTest(f"symbolic links unavailable: {error}")
        before = self.snapshot()
        self.check("--force", "--png", self.image, "--peaks", alias / self.image.name, code=1)
        self.check("--force", "--spectrum", alias / self.source.name, code=1)
        self.assertEqual(self.snapshot(), before)
        self.check("--force", "--peaks", alias / self.peaks.name)
        self.assertTrue(self.peaks.read_bytes().startswith(b"frame,start_sample,"))
        self.assertEqual(set(self.work.iterdir()), {self.source, self.peaks})

    def test_force_replaces_one_name_without_mutating_its_hardlink(self):
        unrelated = self.work / "unrelated.txt"
        unrelated.write_bytes(b"unrelated content")
        inode = unrelated.stat().st_ino
        self.hardlink(unrelated, self.peaks)
        self.check("--force", "--peaks", self.peaks)
        self.assertEqual(unrelated.stat().st_ino, inode)
        self.assertEqual(unrelated.read_bytes(), b"unrelated content")
        self.assertFalse(unrelated.samefile(self.peaks))
        self.assertTrue(self.peaks.read_bytes().startswith(b"frame,start_sample,"))
        self.assertEqual(set(self.work.iterdir()), {self.source, self.peaks, unrelated})


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
