"""Generated cue sources, inspect bounds and WAV publication through the CLI."""

import json
import math
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
import wave


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
FLAG = "--embed-cues"
WAVS = ("audio", "band-audio", "aligned-audio")
GRID = ("--fft", 512, "--hop", 256, "--channel", 1, "--max-hz", 3008)
MODES = {
    "onsets": ("--onset-db", -30, "--onset-radius", 0),
    "events": ("--event-db", -20, "--event-gap", 0, "--event-min", 1),
    "notes": ("--note-gap", 1, "--note-min", 2, "--pitch-low", 120,
              "--pitch-high", 600, "--pitch-threshold", .8, "--a4-hz", 440),
}
PEERS = ("png", "plot", "peaks", "tracks", "features", "spectrum", "psd", "pitch",
         "events", "labels", "stereo", "coherence", "channel-stats", "waveform",
         "envelope", "delay", "bands", "band-plot", "flux", "onsets", "onset-labels",
         "harmonics", "notes", "note-labels", "midi", "cues")
ANALYSIS = (*GRID, *MODES["onsets"], *MODES["events"], *MODES["notes"],
            "--fundamental-hz", 220, "--mark-events", "--mark-onsets",
            "--overlay-tracks", 2, "--phase", "--refine", "--max-width", 10)


def source_wav():
    tones = (220, 220, 0, 220, 440, 440, 0, 440, 0, 220, 0)
    pcm = b"".join(struct.pack("<hh", round(16000 * math.sin(math.tau * hz * i / 8192)), 0)
                   for hz in tones for i in range(512))
    fmt = struct.pack("<4sIHHIIHH", b"fmt ", 16, 1, 2, 8192, 32768, 4, 16)
    # One original marker must stay in --cues but never join the generated list.
    cue = struct.pack("<4sIIII4sIII", b"cue ", 28, 1, 57261, 3, b"data", 0, 0, 3)
    body = b"WAVE" + fmt + struct.pack("<4sI", b"data", len(pcm)) + pcm + cue
    return struct.pack("<4sI", b"RIFF", len(body)) + body


class EmbedCuesCliTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="sg embedded markers ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "marked recording.wav"
        self.source.write_bytes(source_wav())

    def snapshot(self):
        state = {}
        for path in self.root.iterdir():
            stat = path.stat()
            data = path.read_bytes() if stat.st_size <= 1048576 else None
            state[path.name] = stat.st_ino, stat.st_size, stat.st_mtime_ns, data
        return state

    def invoke(self, *args, source=None, code=0):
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

    def export(self, names, *args):
        with tempfile.TemporaryDirectory(dir=self.root) as folder:
            paths = {name: Path(folder) / name for name in names}
            flags = [item for name, path in paths.items() for item in ("--" + name, path)]
            self.invoke(*args, *flags, "--quiet")
            self.assertEqual(set(Path(folder).iterdir()), set(paths.values()))
            return {name: path.read_bytes() for name, path in paths.items()}

    def check_plan(self, mode, *args):
        result = json.loads(self.invoke("--inspect", FLAG, mode, *args))
        upper = min(65536, result["csv"][mode[:-1] + "_rows_upper_bound"])
        for name, channels in (("audio", 1), ("float_audio", 1), ("aligned_audio", 2)):
            audio = result[name]
            if audio is None:
                continue
            self.assertEqual(audio["cue_source"], mode)
            self.assertIsNone(audio["cue_count"])
            self.assertIsNone(audio["file_bytes"])
            self.assertEqual(audio["cue_count_upper_bound"], upper)
            floating = name == "float_audio"
            size = audio["samples"] * (8 if floating else 4) * channels
            header = 58 if floating else 44
            self.assertEqual(audio["data_bytes"], size)
            full = size + (12 + 24 * upper if upper else 0)
            wide = full + header - 8 > (1 << 32) - 1
            self.assertEqual(audio["container"], "RF64" if wide else "RIFF")
            self.assertEqual(audio["file_bytes_upper_bound"], header + (36 if wide else 0) + full)
        return result

    def test_help_and_inspection_bound_uses_the_selected_detector(self):
        self.assertIn(FLAG, subprocess.check_output([BINARY, "--help"], text=True, timeout=10))
        ordinary = json.loads(self.invoke("--inspect", *GRID))
        copied = json.loads(self.invoke("--inspect", *GRID, "--copy-cues"))
        self.assertEqual(copied["audio"]["cue_count"], 1)
        for name in ("audio", "float_audio", "aligned_audio"):
            self.assertNotIn("cue_count", ordinary[name])
            self.assertNotIn("cue_source", ordinary[name])
            self.assertIsInstance(ordinary[name]["file_bytes"], int)
        for mode, controls in (("events", ()), ("notes", ("--note-min", 3)),
                               ("onsets", ("--onset-radius", 5))):
            with self.subTest(mode=mode):
                plan = self.check_plan(mode, *GRID, *controls, "--lag-samples", -17)
                self.assertEqual(plan["audio"]["samples"], 5632)
                self.assertEqual(plan["aligned_audio"]["samples"], 5615)
                self.assertEqual(plan["input"]["cue_count"], 1)
                self.assertEqual(plan["band_audio"], ordinary["band_audio"])
                self.check_plan(mode, *GRID, *controls, "--end-sample", 1)

    def test_each_detector_alone_and_with_every_other_output(self):
        baseline = self.export(PEERS, *ANALYSIS)
        self.assertIn(b"57261,", baseline["cues"])
        counts = {mode: len(baseline[mode].splitlines()) - 1 for mode in MODES}
        self.assertGreater(min(counts.values()), 1)
        self.assertEqual(len(set(counts.values())), 3)
        for mode, controls in MODES.items():
            with self.subTest(source=mode):
                result = self.export((*WAVS, *PEERS), *ANALYSIS, FLAG, mode)
                for name, data in baseline.items():
                    self.assertEqual(result[name], data, name)
                for name in WAVS:
                    # No detector CSV, labels or marks in this invocation.
                    path = self.root / (name + ".wav")
                    self.invoke(*GRID, FLAG, mode, *controls, "--" + name, path, "--force", "--quiet")
                    self.assertEqual(path.read_bytes(), result[name])
                    info = json.loads(self.invoke("--inspect", source=path))["input"]
                    self.assertEqual(info["cue_count"], counts[mode])
                    self.assertEqual(info["samples_per_channel"], 5632)

    def test_silent_selected_channel_does_not_copy_existing_cues(self):
        args = ("--fft", 512, "--hop", 256, "--channel", 2)
        plain = self.export(WAVS, *args)
        for mode, controls in MODES.items():
            with self.subTest(source=mode):
                self.assertEqual(self.export(WAVS, *args, FLAG, mode, *controls), plain)

    def test_invalid_sources_and_dependencies_are_usage_errors(self):
        old = self.root / "prior.wav"
        old.write_bytes(b"previous clip")
        for args in (("--inspect", FLAG), ("--inspect", FLAG, ""),
                     ("--inspect", FLAG, "onsets", "--copy-cues"),
                     ("--notes", "n", FLAG, "notes"), ("--plot", "p", FLAG, "events"),
                     ("--onsets", "o", FLAG, "onsets"), ("--inspect", FLAG, "labels")):
            self.invoke(*args, code=2)
        for args in ((FLAG, "event"), (FLAG, "pitch"), (FLAG, "cues"),
                     (FLAG, "notes", FLAG, "events"), ("--copy-cues", FLAG, "events"),
                     (FLAG, "notes", "--onset-db", -30), (FLAG, "events", "--note-min", 1),
                     (FLAG, "onsets", "--event-gap", 2), (FLAG, "notes", "--midi-bpm", 120),
                     (FLAG, "notes", "--note-min", 0), (FLAG, "events", "--event-db", 1),
                     (FLAG, "onsets", "--onset-radius", 4097)):
            with self.subTest(options=args):
                self.invoke("--force", "--audio", old, "--quiet", "--features", "new", *args, code=2)

    def test_conflicting_targets_do_not_replace_existing_files(self):
        old = self.root / "old.wav"
        old.write_bytes(b"old clip")
        for mode in MODES:
            with self.subTest(mode=mode):
                self.invoke(FLAG, mode, "--audio", old, "--peaks", "new", code=1)
                self.invoke(FLAG, mode, "--force", "--aligned-audio", self.source, "--audio", old, code=1)
                self.invoke(FLAG, mode, "--force", "--band-audio", "same", "--" + mode, "./same", code=1)
                self.invoke(FLAG, mode, "--force", "--audio", old, "--cues", "missing/new", code=1)

    def test_one_more_than_the_marker_limit_is_a_clean_failure(self):
        # 2 MiB of PCM8. Each active window is followed by one silent window.
        # No large output is read, even on a regression that publishes it.
        block = bytes([128, 192, 128, 64]) * 4 + bytes([128]) * 16
        with wave.open(str(self.source), "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(1)
            wav.setframerate(8192)
            wav.writeframes(block * 65537)
        grid = ("--fft", 16, "--hop", 16)
        plan = self.check_plan("events", *grid)
        self.assertIsNone(plan["aligned_audio"])
        self.assertEqual(plan["csv"]["event_rows_upper_bound"], 65537)
        self.assertEqual(plan["audio"]["cue_count_upper_bound"], 65536)
        clip, table = self.root / "prior.wav", self.root / "prior.csv"
        clip.write_bytes(b"old audio")
        table.write_bytes(b"old table")
        error = self.invoke(*grid, FLAG, "events", "--event-db", -18, "--audio", clip,
                            "--cues", table, "--force", "--quiet", code=1)
        self.assertIn("cue", error.lower())


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
