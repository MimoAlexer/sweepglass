"""Check the CLI help index, topic dispatch and read-only command paths."""

import json
from pathlib import Path, PurePosixPath
import re
import shlex
import subprocess
import sys
import tempfile
import unittest
import wave


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
TOPICS = ("input", "display", "tones", "levels", "compare", "stereo", "events", "audio", "files")
# Detect simultaneous omissions from the full list and a topic. Additional
# advertised options are discovered from the CLI and tested automatically.
EXISTING = set("""
--batch --batch-report --fail-fast --allow-float --reassign --summary --summary-file --inspect --png --plot --chroma-png --chroma-plot --mel-png --mel-plot --peaks --tracks --overlay-tracks --pitch --events --labels
--flux --onsets --onset-labels --mark-onsets --onset-db --onset-radius --band-plot
--cues --start-cue --end-cue --copy-cues --embed-cues --mark-cues
--chords --chord-labels --chord-gap --chord-min --triads --triad-db --chroma --midi --midi-bpm --notes --note-labels --note-gap --note-min --a4-hz
--prominence-db --peak-spacing-hz --harmonics --fundamental-hz --harmonic-count
--mark-events --audio --pair-audio --difference-audio --normalized-audio --float-audio --residual-audio --aligned-audio --lag-samples --invert-right --band-audio
--noise-estimator --noise-file --noise-channel --noise-profile --noise-range --noise-factor --reduction-db
--band-gain-db --waveform --envelope --columns --channel-stats --true-peaks --coherence --delay
--max-lag --stereo --loudness --loudness-mode --loudness-range --target-lufs --ceiling-dbtp --loudness-plot --loudness-history --features --mel --mel-bands --mfcc --features-npz --mfcc-deltas --delta-radius --mfcc-count --mfcc-floor-db --bands --bands-per-octave --psd --reference --reference-channel --reference-start --compare --compare-frames --compare-summary --check-error --mark-errors --error-ranges --error-labels --error-limit --error-gap --npz --matrix --complex-matrix --spectrum --fft --window-ms --hop-ms
--window --hop --channel --pair --start-s --end-s --start-sample --end-sample
--min-hz --max-hz --top --phase --refine --track-step --track-gap --event-db
--event-gap --event-min --pitch-low --pitch-high --pitch-threshold --floor-db
--display-floor-db --ceiling-db --reassign-image --log-frequency --max-width --max-height --force --quiet --help --find --version
""".split())
OPTION = re.compile(r"^  (--[a-z][a-z0-9-]*)(?=[\s,=]|$)")


class HelpCliTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="sweepglass help ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def snapshot(self):
        return {p.name: (p.stat().st_ino, p.stat().st_mtime_ns, p.read_bytes())
                for p in self.root.iterdir()}

    def invoke(self, *args, code=0):
        before = self.snapshot()
        p = subprocess.run([BINARY, *args], cwd=self.root, capture_output=True, timeout=10)
        self.assertEqual(self.snapshot(), before, args)
        self.assertEqual(p.returncode, code, f"{args!r}: {p.stderr!r}")
        if code:
            self.assertEqual(p.stdout, b"")
            self.assertTrue(p.stderr.strip())
            return p.stderr.decode("utf-8")
        self.assertEqual(p.stderr, b"")
        self.assertTrue(p.stdout.strip())
        return p.stdout.decode("utf-8")

    def flags(self, page):
        names = []
        for line in page.splitlines():
            if line.startswith("  --"):
                match = OPTION.match(line)
                self.assertIsNotNone(match, line)
                names.append(match[1])
        self.assertTrue(names, page)
        self.assertEqual(len(names), len(set(names)), f"duplicate declarations: {names}")
        return names

    def example(self, page, advertised):
        lines = [s for s in page.splitlines() if s.startswith("  ./sweepglass ")]
        self.assertEqual(len(lines), 1, lines)
        self.assertTrue(lines[0].startswith("  ./sweepglass examples/"))
        words = shlex.split(lines[0])
        self.assertGreaterEqual(len(words), 3)
        self.assertEqual(words[0], "./sweepglass")
        path = PurePosixPath(words[1])
        self.assertEqual(path.parts[0], "examples")
        self.assertNotIn("..", path.parts)
        self.assertEqual(path.suffix.lower(), ".wav")
        options = [word for word in words[2:] if word.startswith("--")]
        self.assertTrue(options, lines[0])
        self.assertFalse(set(options) - set(advertised), lines[0])
        return options

    def test_full_usage_and_all_aliases_keep_one_inspect_example(self):
        page = self.invoke("--help")
        self.assertIn("Usage:", page)
        self.assertIn("INPUT.wav", page)
        self.assertRegex(page, r"(?<!\S)-h(?=[\s,]|$)")
        for args in (("-h",), ("--help", "all"), ("-h", "all")):
            with self.subTest(args=args):
                self.assertEqual(self.invoke(*args), page)
        flags = self.flags(page)
        self.assertFalse(EXISTING - set(flags), "a previously available flag is missing")
        self.assertIn("--inspect", self.example(page, flags))

    def test_each_option_has_exactly_one_group_and_both_aliases(self):
        full = self.flags(self.invoke("--help"))
        owners = {}
        pages = {}
        for topic in TOPICS:
            page = self.invoke("--help", topic)
            self.assertEqual(self.invoke("-h", topic), page, topic)
            self.example(page, full)
            pages[topic] = page
            for name in self.flags(page):
                self.assertNotIn(name, owners, f"{name} already appears under {owners.get(name)}")
                owners[name] = topic
        self.assertEqual(set(owners), set(full))
        self.assertEqual(owners["--phase"], "tones")
        self.assertEqual(owners["--png"], "display")
        self.assertEqual(owners["--bands"], "levels")
        for name in ("--compare", "--check-error", "--reference", "--pair-audio"):
            self.assertEqual(owners[name], "compare")
        # Each topic's options form one contiguous section in the full page.
        for topic in TOPICS:
            positions = [i for i, key in enumerate(full) if owners[key] == topic]
            self.assertEqual(len(positions), positions[-1] - positions[0] + 1, topic)
        for name in full:
            topic = owners[name]
            for alias in (name, name[2:]):
                with self.subTest(topic=topic, alias=alias):
                    self.assertEqual(self.invoke("--help", alias), pages[topic])
        for alias in ("--phase", "phase", "--bands", "png"):
            self.assertEqual(self.invoke("-h", alias), pages[owners["--" + alias.lstrip("-")]])

    def test_unknown_standalone_requests_fail_without_creating_outputs(self):
        (self.root / "missing-topic").write_bytes(b"not an input")
        for prefix in ("--help", "-h"):
            for value in ("missing-topic", "--unknown-option", "phases", "--pngx"):
                with self.subTest(prefix=prefix, value=value):
                    self.invoke(prefix, value, code=2)
        self.invoke("--unknown-option", code=2)

    def test_misspellings_suggest_a_unique_neighbor_without_running_it(self):
        (self.root / "previous.csv").write_bytes(b"keep this table")
        for misspelled, expected in (("--peask", "--peaks"), ("--max-wdith", "--max-width"),
                                     ("--lag-sampels", "--lag-samples"), ("--tqp", "--top")):
            problem = self.invoke("absent.wav", misspelled, "previous.csv", "--force", code=2)
            self.assertIn("Closest option is " + expected, problem)
        # --pop is equally close to --hop and --top.
        for unknown in ("--pop", "--zzzzzzzz", "--" + "a" * 8192):
            self.assertNotIn("Closest option", self.invoke(unknown, code=2))

    def test_one_frame_and_one_bin_summary(self):
        with wave.open(str(self.root / "one.wav"), "wb") as stream:
            stream.setparams((2, 2, 8000, 0, "NONE", "not compressed"))
            stream.writeframes(bytes(4))
        flags = ["--delay", "--stereo", "--features", "--spectrum", "--psd", "--coherence", "--bands"]
        args = [s for option in flags for s in (option, option[2:] + ".csv")]
        summary = subprocess.check_output([BINARY, "one.wav", "--max-hz", "0", *args],
                                          cwd=self.root, text=True, timeout=10)
        for text in ("1 sample/channel", "1 frame x 1 bin,", "1 PSD bin ->", "1 stereo row ->",
                     "1 feature row ->", "1 coherence bin ->", "1 band ->", "1 bin ->"):
            self.assertIn(text, summary)

    def test_embedded_help_never_opens_input_or_replaces_destinations(self):
        page = self.invoke("--help")
        (self.root / "existing.png").write_bytes(b"original result")
        for prefix in ("--help", "-h"):
            for args in (("missing.wav", "--png", "new.png", prefix),
                         ("unreadable.wav", "--force", "--png", "existing.png", prefix),
                         ("--quiet", "--bands", "new.csv", prefix)):
                with self.subTest(args=args):
                    self.assertEqual(self.invoke(*args), page)

    def test_end_of_options_keeps_topic_names_and_help_flags_positional(self):
        for name in ("--help", "-h", "--version", "--phase", "tones"):
            with self.subTest(filename=name):
                with wave.open(str(self.root / name), "wb") as stream:
                    stream.setnchannels(1)
                    stream.setsampwidth(2)
                    stream.setframerate(8000)
                    stream.writeframes(bytes(64))
                info = json.loads(self.invoke("--inspect", "--", name))
                self.assertEqual(info["input"]["samples_per_channel"], 32)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
