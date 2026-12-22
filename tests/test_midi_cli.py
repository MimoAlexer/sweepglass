"""Process-level contracts and publication checks for the SMF0 exporter."""

import math
import os
from pathlib import Path
import signal
import struct
import subprocess
import sys
import tempfile
import unittest
import wave

try:
    import resource
except ImportError:
    resource = None


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
GRID = ("--fft", 512, "--hop", 512, "--channel", 1)
LIMITS = ("--pitch-low", 120, "--pitch-high", 600, "--pitch-threshold", .8)
PEERS = ("png", "plot", "peaks", "tracks", "features", "spectrum", "psd", "pitch",
         "events", "labels", "stereo", "coherence", "channel-stats", "audio", "band-audio",
         "waveform", "envelope", "delay", "aligned-audio", "bands", "band-plot", "flux",
         "onsets", "onset-labels", "harmonics", "notes", "note-labels")
# Limit only the test child. Even a silent track must exceed 25 bytes.
LIMITED_EXEC = """
import os, resource, signal, sys
try:
    signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
    resource.setrlimit(resource.RLIMIT_FSIZE, (25, 25))
except (OSError, ValueError) as error:
    print(error, file=sys.stderr)
    sys.exit(77)
os.execv(sys.argv[1], sys.argv[1:])
"""


class MidiCliTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="sweepglass midi ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "private_melody_R57.wav"
        self.target = self.root / "private_notes_F25.mid"
        self.write((220, 220, 0, 220, 440, 440, 0, 440, 0, 220, 0))

    def write(self, tones, size=512, rate=8192):
        def block(hz):
            return b"".join(struct.pack("<hh", round(16000 * math.sin(math.tau * hz * i / rate)), 0)
                            for i in range(size))

        blocks = {hz: block(hz) for hz in set(tones)}
        with wave.open(str(self.source), "wb") as wav:
            wav.setnchannels(2)
            wav.setsampwidth(2)
            wav.setframerate(rate)
            wav.writeframes(b"".join(blocks[hz] for hz in tones))

    def snapshot(self):
        return {p.name: (p.stat().st_ino, p.stat().st_mtime_ns, p.read_bytes())
                for p in self.root.iterdir()}

    def invoke(self, *args, code=0, limited=False):
        before = self.snapshot() if code or "--inspect" in args else None
        command = [BINARY, self.source, *args]
        if limited:
            command = [sys.executable, "-B", "-c", LIMITED_EXEC, *command]
        p = subprocess.run(list(map(str, command)), cwd=self.root, capture_output=True,
                           text=True, timeout=15)
        if limited and p.returncode == 77:
            self.skipTest(p.stderr)
        self.assertEqual(p.returncode, code, f"{args!r}\n{p.stderr}")
        if before is not None:
            self.assertEqual(self.snapshot(), before)
        if code or "--quiet" in args:
            self.assertEqual(p.stdout, "")
        if code:
            self.assertIn("sweepglass:", p.stderr)
            if limited:
                self.assertIn(self.target.name, p.stderr)
            self.assertNotIn(".sweepglass-", p.stderr)
        else:
            self.assertEqual(p.stderr, "")
        return p.stdout

    def export(self, names, *args):
        with tempfile.TemporaryDirectory(dir=self.root) as folder:
            paths = {name: Path(folder) / name for name in names}
            flags = [item for name, path in paths.items() for item in ("--" + name, path)]
            self.invoke(*args, *flags, "--quiet")
            self.assertEqual(set(Path(folder).iterdir()), set(paths.values()))
            return {name: path.read_bytes() for name, path in paths.items()}

    def check_length(self, data):
        self.assertEqual(data[:12], b"MThd\x00\x00\x00\x06\x00\x00\x00\x01")
        self.assertEqual(data[14:18], b"MTrk")
        self.assertEqual(int.from_bytes(data[18:22], "big"), len(data) - 22)
        self.assertTrue(data.endswith(b"\xff\x2f\x00"))
        self.assertNotIn(b"private_melody_R57", data)
        self.assertNotIn(b"private_notes_F25", data)

    def save(self, count, skipped, *args):
        summary = self.invoke(*args, "--midi", self.target, "--force")
        unit = "note" if count == 1 else "notes"
        self.assertIn(f"{count} MIDI {unit}, {skipped} skipped", summary)
        self.assertIn(self.target.name, summary)
        data = self.target.read_bytes()
        self.check_length(data)
        return data

    def test_help_standalone_defaults_bpm_and_pitch_controls(self):
        help_text = subprocess.check_output([BINARY, "--help"], text=True, timeout=10)
        for flag in ("--midi", "--midi-bpm"):
            self.assertIn(flag, help_text)
        default = self.save(2, 0, *GRID)
        self.assertEqual(set(self.root.iterdir()), {self.source, self.target})
        explicit = self.export(("midi",), *GRID, "--a4-hz", 440, "--note-min", 2,
                               "--note-gap", 0, "--midi-bpm", 120)
        self.assertEqual(default, explicit["midi"])
        for tempo in (20, 300):
            self.assertNotEqual(default, self.save(2, 0, *GRID, "--midi-bpm", tempo))
        self.save(5, 0, *GRID, *LIMITS, "--note-min", 1)
        self.save(2, 0, *GRID, *LIMITS, "--note-min", 3, "--note-gap", 1)
        self.save(0, 0, *GRID, "--note-min", 4, "--note-gap", 65535)

    def test_silence_and_out_of_range_keys(self):
        self.save(0, 0, "--fft", 512, "--hop", 512, "--channel", 2)
        for reference, count in ((1e-307, 0), (1e307, 0), (13.75, 1), (14080, 1)):
            with self.subTest(a4=reference):
                self.save(count, 2 - count, *GRID, "--a4-hz", reference)

    def test_positive_duration_that_rounds_to_zero_ticks(self):
        # Even the largest positive metrical division cannot span half a
        # tick in 128 samples at this rate and 20 bpm. The key is A4.
        rate = 1 << 22
        self.write((rate // 16,), 128, rate)
        self.save(0, 1, "--fft", 128, "--hop", 128, "--a4-hz", rate // 16,
                  "--note-min", 1, "--midi-bpm", 20, "--notes", "kept.csv")
        self.assertEqual(len((self.root / "kept.csv").read_bytes().splitlines()), 2)

    def test_length_patch_survives_multiple_stream_buffers(self):
        self.write((256, 512) * 1024, 128)
        data = self.save(2048, 0, "--fft", 128, "--hop", 128, "--note-min", 1)
        self.assertGreater(len(data), 8192)

    def test_existing_exports_are_unchanged(self):
        common = ("--fft", 512, "--hop", 256, "--channel", 1, *LIMITS, "--a4-hz", 442,
                  "--note-min", 1, "--note-gap", 1)
        options = ("--overlay-tracks", 2, "--refine", "--phase", "--log-frequency",
                   "--event-db", -40, "--mark-events", "--onset-db", -50, "--mark-onsets",
                   "--fundamental-hz", 220, "--bands-per-octave", 6, "--display-floor-db", -75,
                   "--max-width", 10, "--max-height", 20, "--lag-samples", 3)
        baseline = self.export(PEERS, *common, *options)
        baseline.update(self.export(("midi",), *common, "--midi-bpm", 137))
        combined = self.export((*PEERS, "midi"), *common, *options, "--midi-bpm", 137)
        for name, data in baseline.items():
            self.assertEqual(combined[name], data, name)

    def test_usage_and_path_failures_do_not_publish(self):
        self.target.write_bytes(b"previous MIDI file")
        for args in (("--midi",), ("--midi", ""), ("--midi", "a", "--midi", "b"),
                     ("--midi", "a", "--inspect"), ("--inspect", "--midi-bpm", 120),
                     ("--notes", "a", "--midi-bpm", 120), ("--note-labels", "a", "--midi-bpm", 120),
                     ("--midi", "a", "--midi-bpm"), ("--midi", "a", "--midi-bpm", 120, "--midi-bpm", 90)):
            with self.subTest(options=args):
                self.invoke(*GRID, *args, code=2)
        for flag, bad in (("--midi-bpm", (-1, 0, 19, 301, "120.5", "1e2", 1 << 64)),
                          ("--note-min", (0,)), ("--note-gap", (65536,)),
                          ("--a4-hz", (0, "inf")), ("--pitch-threshold", (1.1,))):
            for value in bad:
                with self.subTest(flag=flag, value=value):
                    self.invoke(*GRID, "--force", "--quiet", "--midi", self.target,
                                "--notes", "new", flag, value, code=2)
        self.invoke("--midi", self.target, "--pitch", "new", code=1)
        self.invoke("--midi", self.source, "--force", "--notes", self.target, code=1)
        self.invoke("--midi", "missing/file", "--force", "--notes", self.target, code=1)
        for name in PEERS:
            with self.subTest(peer=name):
                flags = ("--fundamental-hz", 220) if name == "harmonics" else ()
                self.invoke("--force", "--midi", "same", "--" + name, "./same", *flags, code=1)
        original = self.source.read_bytes()
        self.invoke(*GRID, "--force", "--quiet", "--midi", self.target)
        self.check_length(self.target.read_bytes())
        self.assertEqual(self.source.read_bytes(), original)

    @unittest.skipUnless(os.name == "posix" and hasattr(resource, "RLIMIT_FSIZE")
                         and hasattr(signal, "SIGXFSZ"), "requires POSIX file-size limits")
    def test_buffered_write_failure_keeps_midi_and_peer(self):
        # A silent note label file fits in zero bytes. The MIDI stream fails
        # on flush, so neither pre-existing file may have been replaced.
        self.target.write_bytes(b"prior track")
        labels = self.root / "prior labels.txt"
        labels.write_bytes(b"prior labels")
        self.invoke("--channel", 2, "--midi", self.target, "--note-labels", labels,
                    "--force", "--quiet", code=1, limited=True)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
