"""Read-only option discovery through the public Sweepglass executable."""

import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
import wave


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
FIND = "--find"
HEADING = re.compile(r"\(--help ([a-z]+)\)$")


class FindCliTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="sweepglass find ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        with wave.open(str(self.root / "existing.wav"), "wb") as stream:
            stream.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
            stream.writeframes(bytes(128))
        (self.root / "existing.csv").write_bytes(b"keep this result")
        (self.root / "phase").write_bytes(b"not a recording")

    def snapshot(self):
        return {p.name: (p.stat().st_ino, p.stat().st_mtime_ns, p.read_bytes())
                for p in self.root.iterdir()}

    def invoke(self, *args, code=0):
        before = self.snapshot()
        result = subprocess.run([BINARY, *args], cwd=self.root, capture_output=True, timeout=10)
        self.assertEqual(self.snapshot(), before, args)
        self.assertEqual(result.returncode, code, f"{args!r} {result.stderr!r}")
        if code:
            self.assertEqual(result.stdout, b"")
            self.assertTrue(result.stderr.strip())
            return result.stderr.decode()
        self.assertEqual(result.stderr, b"")
        self.assertTrue(result.stdout.strip())
        return result.stdout.decode()

    def options(self, page):
        grouped, topic, seen = {}, None, set()
        for line in page.splitlines():
            match = HEADING.search(line)
            if match:
                topic = match[1]
                self.assertNotIn(topic, seen, page)
                seen.add(topic)
            if line.startswith("  --"):
                key = line.split()[0].rstrip(",")
                self.assertIsNotNone(topic, line)
                self.assertNotIn(key, grouped, page)
                grouped[key] = (topic, line)
        return grouped

    def test_results_reuse_the_full_help_entries_and_topics(self):
        full = self.options(self.invoke("--help"))
        self.assertEqual(full[FIND][0], "files")
        self.assertEqual(self.invoke("--help", FIND), self.invoke("--help", "files"))
        for query, required in (("--phase", ("--phase",)), ("(PhASe)!", ("--phase",)),
                                ("audio", ("--audio", "--pair-audio", "--float-audio")),
                                ("pitch clarity", ("--pitch-threshold",)),
                                ("--help", ("--help",)), ("--version", ("--version",)),
                                ("--force", ("--force",)), (FIND, (FIND,))):
            with self.subTest(query=query):
                result = self.options(self.invoke(FIND, query))
                self.assertTrue(set(required).issubset(result), result)
                self.assertLess(len(result), len(full))
                if query == "pitch clarity":
                    self.assertNotIn("--pitch-high", result)
                    self.assertNotIn("--pitch-low", result)
                for flag, entry in result.items():
                    self.assertEqual(entry, full[flag])

    def test_unknown_and_boundary_queries_are_successful_searches(self):
        for query in ("zzqxv773482915x", "8" * 256):
            with self.subTest(query=query):
                output = self.invoke(FIND, query)
                self.assertIn("No matching options", output)
                self.assertFalse(self.options(output))
        self.assertEqual(self.options(self.invoke(FIND, "-" * 255 + "z")),
                         self.options(self.invoke(FIND, "z")))
        self.invoke(FIND, "existing.wav")
        self.invoke(FIND, "existing.csv")
        self.invoke(FIND, "phase")

    def test_missing_empty_or_overlong_arguments_are_usage_errors(self):
        self.invoke(FIND, code=2)
        for query in ("", " \t\n", "--", "!, ...?!", "_" * 256, "x" * 257, "x" * 8192):
            with self.subTest(query=query):
                self.invoke(FIND, query, code=2)
        if sys.getfilesystemencoding() == "utf-8":
            accent = "\N{LATIN SMALL LETTER E WITH ACUTE}"
            self.invoke(FIND, accent * 128, code=2)
            self.invoke(FIND, "x" * 254 + accent)
            self.invoke(FIND, "x" * 255 + accent, code=2)

    def test_extra_or_embedded_search_never_runs_an_export(self):
        for args in ((FIND, "pitch", "clarity"), (FIND, "phase", "--quiet"),
                     (FIND, "--png", "new.png"), (FIND, "phase", "--help"),
                     ("existing.wav", FIND, "phase"), ("missing.wav", FIND, "phase"),
                     ("existing.wav", "--peaks", "existing.csv", "--force", FIND, "phase"),
                     ("--quiet", FIND, "phase", "--spectrum", "new.csv", "existing.wav"),
                     (FIND, "existing.wav", "--peaks", "existing.csv", "--force")):
            with self.subTest(args=args):
                self.invoke(*args, code=2)
        for first in ("--help", "--version"):
            self.assertEqual(self.invoke(first, FIND, "phase"), self.invoke(first))
        typo = self.invoke("--fnid", "phase", code=2)
        self.assertIn("Closest option is --find", typo)

    def test_positional_input_keeps_its_literal_name(self):
        (self.root / FIND).write_bytes((self.root / "existing.wav").read_bytes())
        plan = json.loads(self.invoke("--inspect", "--", FIND))
        self.assertEqual(plan["input"]["samples_per_channel"], 64)
        self.assertIn("--find", self.options(self.invoke(FIND, FIND)))


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
