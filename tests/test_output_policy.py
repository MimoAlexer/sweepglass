"""Interpose filesystem changes after Sweepglass stages a multi-file export.

Only the disposable CLI child is paused, using POSIX job control. Waiting for
both temporary files avoids assuming an analysis duration or a machine speed.
"""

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
CAN_PAUSE = all(hasattr(signal, name) for name in ("SIGSTOP", "SIGCONT")) and hasattr(os, "WUNTRACED")


def snapshot(folder, ignore=()):
    # lstat rather than stat so a dangling link is also an observable entry.
    result = {}
    for path in folder.iterdir():
        if path in ignore:
            continue
        info = path.lstat()
        payload = (os.readlink(path) if stat.S_ISLNK(info.st_mode)
                   else path.read_bytes() if stat.S_ISREG(info.st_mode) else None)
        result[path.name] = (info.st_mode, info.st_ino, payload)
    return result


def prepare(folder, *, force, existed, hop):
    source = folder / "clip.wav"
    with wave.open(str(source), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(1)
        out.setframerate(8192)
        out.writeframes(bytes(range(256)) * 256)
    if force:
        (folder / "first.png").write_bytes(b"previous image")
    if existed:
        (folder / "last.csv").write_bytes(b"previous CSV")
    return [str(BINARY), "clip.wav", "--quiet", "--fft", "1024", "--hop", str(hop),
            "--max-width", "48", "--max-height", "48", "--png", "first.png",
            "--features", "last.csv"] + (["--force"] if force else [])


def pause_after_staging(child, folder):
    deadline = time.monotonic() + 15
    while child.poll() is None:
        if time.monotonic() >= deadline:
            raise TimeoutError("CLI did not start staging outputs within 15 seconds")
        staged = list(folder.glob(".sweepglass-*"))
        if len(staged) == 2:
            child.send_signal(signal.SIGSTOP)
            if child.returncode is not None:
                break
            _, status = os.waitpid(child.pid, os.WUNTRACED)
            if not os.WIFSTOPPED(status):
                child.returncode = os.waitstatus_to_exitcode(status)
                break
            if all(path.is_file() for path in staged):
                return staged
            child.send_signal(signal.SIGCONT)
            break
        try:
            child.wait(timeout=.001)
        except subprocess.TimeoutExpired:
            pass
    return []


@unittest.skipUnless(CAN_PAUSE, "requires POSIX job control")
class PublicationTests(unittest.TestCase):
    def conflict(self, mutate, *, force=True, existed=False):
        # If scheduling let the child finish before the stop, repeat in a new
        # directory with a smaller hop to increase the available observation time.
        for hop in (32, 8, 2):
            with tempfile.TemporaryDirectory(prefix="sweepglass publication ") as tmp:
                folder = Path(tmp)
                cmd = prepare(folder, force=force, existed=existed, hop=hop)
                with subprocess.Popen(cmd, cwd=folder, stdout=subprocess.PIPE,
                                      stderr=subprocess.PIPE) as child:
                    try:
                        staged = pause_after_staging(child, folder)
                        if not staged:
                            _, err = child.communicate(timeout=30)
                            self.assertEqual(child.returncode, 0, err)
                            continue
                        mutate(folder / "last.csv")
                        expected = snapshot(folder, ignore=staged)
                        child.send_signal(signal.SIGCONT)
                        out, err = child.communicate(timeout=30)
                    finally:
                        if child.poll() is None:
                            child.kill()
                            child.communicate()
                after = snapshot(folder)
                changed = sorted(k for k in expected.keys() | after.keys()
                                 if expected.get(k) != after.get(k))
                self.assertEqual((child.returncode, changed), (1, []),
                                 f"exit {child.returncode}, changed names {changed}, stderr {err!r}")
                self.assertEqual(out, b"")
                self.assertIn(b"sweepglass:", err)
                return
        self.skipTest("CLI completed before it could be paused on every attempt")

    def test_force_replaces_existing_and_creates_missing_together(self):
        with tempfile.TemporaryDirectory(prefix="sweepglass stable ") as tmp:
            folder = Path(tmp)
            cmd = prepare(folder, force=True, existed=False, hop=1024)
            result = subprocess.run(cmd, cwd=folder, capture_output=True, timeout=15)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue((folder / "first.png").read_bytes().startswith(b"\x89PNG\r\n\x1a\n"))
            self.assertTrue((folder / "last.csv").read_text().startswith("frame,start_sample,"))
            self.assertEqual(set(snapshot(folder)), {"clip.wav", "first.png", "last.csv"})

    def test_force_protects_new_regular_file(self):
        self.conflict(lambda path: path.write_bytes(b"new owner's data"))

    def test_default_rechecks_all_paths_before_publishing_the_first(self):
        self.conflict(lambda path: path.write_bytes(b"another export"), force=False)

    def test_force_protects_concurrent_in_place_edits(self):
        self.conflict(lambda path: path.write_bytes(b"modified in the original file"), existed=True)

    def test_force_protects_changed_regular_identity(self):
        def replace(path):
            competitor = path.with_name("competitor")
            competitor.write_bytes(b"different file")
            competitor.replace(path)  # replacement cannot reuse the old inode

        self.conflict(replace, existed=True)

    def test_force_preserves_earlier_export_if_later_path_becomes_directory(self):
        self.conflict(lambda path: path.mkdir())

    def test_force_protects_new_and_replaced_symlinks(self):
        for existed, target in ((False, "clip.wav"), (True, "first.png"), (False, "absent")):
            with self.subTest(existed=existed, target=target):
                def link(path):
                    if existed:
                        path.unlink()
                    try:
                        path.symlink_to(target)
                    except (OSError, NotImplementedError) as error:
                        self.skipTest(f"symbolic links unavailable: {error}")

                self.conflict(link, existed=existed)

    def test_force_protects_late_input_and_output_hardlink_aliases(self):
        for target in ("clip.wav", "first.png"):
            with self.subTest(target=target):
                def link(path):
                    try:
                        os.link(path.with_name(target), path)
                    except (OSError, NotImplementedError) as error:
                        self.skipTest(f"hard links unavailable: {error}")

                self.conflict(link)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
