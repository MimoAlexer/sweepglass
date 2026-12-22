"""POSIX publication checks using only a disposable CLI child and local fixtures."""

import os
from pathlib import Path
import signal
import stat
import subprocess
import sys
import tempfile
import time
import unittest
import wave


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
CAN_PAUSE = hasattr(os, "WUNTRACED") and all(
    hasattr(signal, name) for name in ("SIGSTOP", "SIGCONT", "SIGINT", "SIGTERM")
)


def snapshot(root, ignore=()):
    """Track the file identities, names and bytes, even after directory moves."""
    files = {}
    for path in root.rglob("*"):
        info = path.lstat()
        identity = (info.st_dev, info.st_ino)
        if identity in ignore:
            continue
        data = (path.read_bytes() if stat.S_ISREG(info.st_mode)
                else os.readlink(path) if stat.S_ISLNK(info.st_mode) else None)
        files[str(path.relative_to(root))] = (identity, info.st_mode, data)
    return files


def pause_during_analysis(child, root):
    # Wait for the CSV to start filling. This avoids testing startup before the
    # cancellation handlers are installed. The PNG is written after analysis.
    deadline = time.monotonic() + 10
    while child.poll() is None:
        if time.monotonic() >= deadline:
            raise TimeoutError("CLI did not begin writing its analysis")
        reports = list((root / "reports").glob(".sweepglass-*"))
        images = list(root.glob(".sweepglass-*"))
        try:
            writing = len(reports) == len(images) == 1 and reports[0].stat().st_size > 0
        except FileNotFoundError:
            break  # Already being published. Retry with more analysis frames.
        if writing:
            child.send_signal(signal.SIGSTOP)
            if child.returncode is not None:
                break
            _, status = os.waitpid(child.pid, os.WUNTRACED)
            if not os.WIFSTOPPED(status):
                child.returncode = os.waitstatus_to_exitcode(status)
                break
            if reports[0].is_file() and images[0].is_file() and images[0].stat().st_size == 0:
                return reports[0], images[0]
            child.send_signal(signal.SIGCONT)
            break
        try:
            child.wait(timeout=.001)
        except subprocess.TimeoutExpired:
            pass
    return None


@unittest.skipUnless(CAN_PAUSE, "requires POSIX job control")
class PublicationInterruptTests(unittest.TestCase):
    def check_run(self, change=None, cancel=None):
        for hop in (32, 8, 2):
            with tempfile.TemporaryDirectory(prefix="sweepglass interruption ") as tmp:
                root = Path(tmp)
                (root / "reports").mkdir()
                (root / "reports" / "note").write_bytes(b"unrelated report")
                (root / "first.png").write_bytes(b"original image")
                with wave.open(str(root / "clip.wav"), "wb") as audio:
                    audio.setnchannels(1)
                    audio.setframerate(8192)
                    audio.setsampwidth(1)
                    audio.writeframes(bytes(range(256)) * 128)
                cmd = [BINARY, "clip.wav", "--quiet", "--force", "--fft", "1024",
                       "--hop", str(hop), "--max-width", "48", "--max-height", "48",
                       "--png", "first.png", "--features", "reports/last.csv"]
                with subprocess.Popen(cmd, cwd=root, stdout=subprocess.PIPE,
                                      stderr=subprocess.PIPE) as child:
                    try:
                        staged = pause_during_analysis(child, root)
                        if not staged:
                            _, err = child.communicate(timeout=15)
                            self.assertEqual(child.returncode, 0, err)
                            continue
                        original = {(s.st_dev, s.st_ino) for s in (p.stat() for p in staged)}
                        if change:
                            change(staged[0])
                        # Ignore the CLI's own staging inodes only. A replacement at
                        # the same pathname belongs to someone else and must stay.
                        expected = snapshot(root, ignore=original)
                        if cancel:
                            child.send_signal(cancel)
                        child.send_signal(signal.SIGCONT)
                        out, err = child.communicate(timeout=15)
                    finally:
                        if child.poll() is None:
                            child.kill()
                            child.communicate()
                after = snapshot(root)
                changed = sorted(k for k in expected.keys() | after.keys()
                                 if expected.get(k) != after.get(k))
                self.assertEqual((child.returncode, changed), (128 + cancel if cancel else 1, []),
                                 f"exit {child.returncode}, changed names {changed}, stderr {err!r}")
                self.assertEqual(out, b"")
                return
        self.skipTest("CLI finished before it could be paused on every attempt")

    def test_move_second_parent_during_analysis(self):
        self.check_run(lambda p: p.parent.rename(p.parent.with_name("moved")))

    def test_replace_second_parent_with_another_directory(self):
        def replace_parent(p):
            p.parent.rename(p.parent.with_name("moved"))
            p.parent.mkdir()
            # A coincidentally named entry in the new directory is unrelated.
            p.write_bytes(b"another writer's file")

        self.check_run(replace_parent)

    def test_removed_staging_entry_prevents_partial_publication(self):
        self.check_run(lambda p: p.unlink())

    def test_preserve_unrelated_regular_replacement(self):
        def replace(p):
            other = p.with_name("new")
            other.write_bytes(b"another writer's file")
            other.replace(p)

        self.check_run(replace)

    def test_preserve_unrelated_symlink_replacement(self):
        def replace(p):
            other = p.with_name("new")
            try:
                other.symlink_to("note")
            except (OSError, NotImplementedError) as error:
                self.skipTest(f"symbolic links unavailable: {error}")
            other.replace(p)

        self.check_run(replace)

    def test_cancel_before_publication(self):
        for sig in (signal.SIGINT, signal.SIGTERM):
            with self.subTest(signal=sig):
                self.check_run(cancel=sig)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
