"""Compare --find with a separate search over the native --help declarations."""

from pathlib import Path
import re
import subprocess
import sys
import unittest


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"


def output(*args):
    # Exercise the same UTF-8 separator bytes even with an ASCII filesystem locale.
    proc = subprocess.run([BINARY, *(s.encode("utf-8") for s in args)], capture_output=True, timeout=10)
    if proc.returncode:
        raise AssertionError((args, proc.returncode, proc.stderr))
    return proc.stdout


class FindOracleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.flags = [line for line in output("--help").splitlines() if line.startswith(b"  --")]
        if not cls.flags:
            raise AssertionError("No declarations in --help")

    def check(self, query):
        # Match ASCII bytes only. A non-ASCII letter separates terms even
        # when Unicode-aware tokenization would read a single word.
        tokens = re.findall(rb"[a-z0-9]+", query.encode("utf-8").lower())
        self.assertTrue(tokens)
        expected = [line for line in self.flags if all(t in line.lower() for t in tokens)]
        raw = output("--find", query)
        observed = [line for line in raw.splitlines() if line.lstrip().startswith(b"--")]
        self.assertEqual(observed, expected)
        self.assertEqual(b"No matching options" in raw, not expected)
        return expected

    def test_every_declaration_in_help_order(self):
        # Use a broad substring to check the full result without running
        # one process per flag. Cover additional wording as needed.
        remaining = set(self.flags)
        for letter in ("E", "a", "i", "o", "u", "y"):
            if not remaining:
                break
            remaining.difference_update(self.check(letter))
        self.assertFalse(remaining)

    def test_syntax_metavariables_and_description(self):
        queries = (
            "--help", "--VERSion", "--find", "LEFT,Right", "MoDE Cue",
            "32769_height", " 65536\tFFT ", "DBFS   90", "nPy C16", "a4:Hz",
            "gap/65535", "---PEAK_spacing-hz", "JSON summary", "PCM32 waV",
            "aligned+invert", "robust—NOISE…median", "rMs\nchan", "FILE fram lev",
            "--chEck-error", "ploT…mArk", "tracKÉmidi", "frame frame", "power BIN",
        )
        for query in queries:
            with self.subTest(query=query):
                self.check(query)

    def test_topic_words_separate_lines_and_absent_terms(self):
        for query in ("diagnostics", "stereo runner", "median melody",
                      "transient", "oscilloscopesZX77"):
            with self.subTest(query=query):
                self.check(query)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
