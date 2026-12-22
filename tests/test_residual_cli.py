"""Residual PCM export, metadata, CLI compatibility and publication safety."""

import json
import math
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
KEY = "residual-audio"
FLAG = "--" + KEY
CROP = ("--start-sample", 17, "--end-sample", 5482)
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
            "--fundamental-hz", 220, "--log-frequency",
            "--overlay-tracks", 2, "--phase", "--refine", "--max-width", 10)


def cues(*points):
    entries = b"".join(struct.pack("<II4sIII", key, k, b"data", 0, 0, k) for key, k in points)
    return struct.pack("<4sII", b"cue ", 4 + len(entries), len(points)) + entries


def source_wav(metadata=cues((4, 0), (9, 17), (11, 1024), (72, 5482), (99, 5632))):
    tones = (220, 220, 0, 220, 440, 440, 0, 440, 0, 220, 0)
    pcm = b"".join(struct.pack("<hh", round(16000 * math.sin(math.tau * hz * i / 8192)), 0)
                   for hz in tones for i in range(512))
    fmt = struct.pack("<4sIHHIIHH", b"fmt ", 16, 1, 2, 8192, 32768, 4, 16)
    body = b"WAVE" + fmt + struct.pack("<4sI", b"data", len(pcm)) + pcm + metadata
    return struct.pack("<4sI", b"RIFF", len(body)) + body


class ResidualCliTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="residual cli ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "take.wav"
        self.source.write_bytes(source_wav())
        self.room = self.root / "room.wav"
        self.room.write_bytes(source_wav(b""))
        self.result = self.root / "difference audio.wav"
        self.noise = ("--noise-file", self.room, "--noise-channel", 1,
                      "--noise-range", "0:4096", "--noise-estimator", "robust",
                      "--noise-factor", .75, "--reduction-db", 24, "--band-gain-db", -6)

    def snapshot(self):
        state = {}
        for path in self.root.iterdir():
            stat = path.lstat()
            data = os.readlink(path) if path.is_symlink() else path.read_bytes()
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

    def export(self, names, *args, source=None):
        with tempfile.TemporaryDirectory(dir=self.root) as folder:
            paths = {name: Path(folder) / name for name in names}
            flags = [item for name, path in paths.items() for item in ("--" + name, path)]
            self.invoke(*args, *flags, "--quiet", source=source)
            self.assertEqual(set(Path(folder).iterdir()), set(paths.values()))
            return {name: path.read_bytes() for name, path in paths.items()}

    def split_wav(self, data, samples):
        self.assertEqual(data[:4], b"RIFF")
        self.assertEqual(struct.unpack_from("<I", data, 4)[0], len(data) - 8)
        self.assertEqual(data[8:16], b"WAVEfmt ")
        self.assertEqual(struct.unpack_from("<IHHIIHH4sI", data, 16),
                         (16, 1, 1, 8192, 32768, 4, 32, b"data", 4 * samples))
        end = 44 + samples * 4
        self.assertGreaterEqual(len(data), end)
        return data[44:end], data[end:]

    def test_bare_output_and_plan(self):
        self.assertIn(FLAG, subprocess.check_output([BINARY, "--help"], text=True, timeout=10))
        plan = json.loads(self.invoke("--inspect"))
        self.assertNotIn("residual_audio", plan)
        self.assertTrue(plan["band_audio"]["fits_limits"])
        summary = self.invoke(FLAG, self.result)
        self.assertIn(self.result.name, summary)
        raw = self.result.read_bytes()
        self.assertEqual(len(raw), plan["audio"]["file_bytes"])
        pcm, markers = self.split_wav(raw, 5632)
        self.assertEqual(pcm, bytes(5632 * 4))
        self.assertEqual(markers, b"")
        self.assertEqual(set(self.root.iterdir()), {self.source, self.room, self.result})
        self.invoke(FLAG, self.result, "--force", "--quiet", "--band-gain-db", 0)
        self.assertEqual(self.result.read_bytes(), raw)

    def test_closed_crop_and_copied_cue_chunk(self):
        args = (*GRID, *CROP, "--copy-cues")
        plan = json.loads(self.invoke(*args, "--inspect"))
        self.assertNotIn("residual_audio", plan)
        self.assertEqual(plan["audio"]["cue_count"], 3)
        plain = self.export((KEY,), *args)[KEY]
        group = self.export(("audio", "band-audio", KEY), *args)
        self.assertEqual(plain, group[KEY])
        expected = cues((9, 0), (11, 1007), (72, 5465))
        for data in group.values():
            self.assertEqual(len(data), plan["audio"]["file_bytes"])
            _, tail = self.split_wav(data, 5465)
            self.assertEqual(tail, expected)

    def test_embedded_markers_describe_original_even_when_residual_is_silent(self):
        for mode, controls in MODES.items():
            with self.subTest(mode=mode):
                # Remove the frequency crop so the residual is identically zero.
                args = ("--fft", 512, "--hop", 256, "--channel", 1,
                        "--embed-cues", mode, *controls)
                standalone = self.export((KEY,), *args)[KEY]
                group = self.export((KEY, "band-audio", "audio", mode), *args)
                self.assertEqual(group[KEY], standalone)
                count = len(group[mode].splitlines()) - 1
                self.assertGreater(count, 0)
                pcm, tail = self.split_wav(standalone, 5632)
                self.assertEqual(pcm, bytes(5632 * 4))
                self.assertEqual(tail[:12], struct.pack("<4sII", b"cue ", 4 + count * 24, count))
                for name in ("audio", "band-audio"):
                    self.assertEqual(self.split_wav(group[name], 5632)[1], tail)

    def test_noise_exports_together_and_alone_preserve_all_peers(self):
        names = (*PEERS, *WAVS, "noise-profile")
        self.assertEqual(len(set(names)), 30)
        settings = (*ANALYSIS, *CROP, *self.noise, "--copy-cues",
                    "--mark-events", "--mark-onsets", "--mark-cues")
        baseline = self.export(names, *settings)
        combined = self.export((*names, KEY), *settings)
        for name in names:
            self.assertEqual(combined[name], baseline[name], name)
        single = self.export((KEY,), *GRID, *CROP, *self.noise, "--copy-cues")
        self.assertEqual(single[KEY], combined[KEY])
        pcm, extra = self.split_wav(single[KEY], 5465)
        self.assertTrue(any(pcm))
        self.assertEqual(extra, self.split_wav(combined["audio"], 5465)[1])
        # Exercise an internal reference without a profile CSV or filter WAV.
        args = ("--fft", 512, "--window", 256, "--hop", 117, *CROP,
                "--noise-range", "0:1024", "--reduction-db", 20, "--noise-factor", 2)
        local = self.export((KEY,), *args)[KEY]
        peers = self.export(("audio", KEY, "band-audio", "noise-profile"), *args)
        self.assertEqual(local, peers[KEY])
        self.assertTrue(any(self.split_wav(local, 5465)[0]))

    def test_synthesis_limits_and_invalid_options_preserve_outputs(self):
        self.result.write_bytes(b"prior residual")
        for options in (
            (FLAG,), (FLAG, ""), (FLAG, "new", FLAG, self.result), ("--inspect", FLAG, "new"),
            (FLAG, "a", "--fft", 128, "--window", 64, "--hop", 33),
            (FLAG, "b", "--band-gain-db", -120.01), (FLAG, "c", "--band-gain-db", .01),
            (FLAG, "d", "--noise-channel", 1), (FLAG, "e", "--noise-factor", .5),
            (FLAG, "f", "--lag-samples", 1), (FLAG, "g", "--copy-cues", "--embed-cues", "events"),
        ):
            with self.subTest(options=options):
                self.invoke(*options, code=2)
        boundary = ("--fft", 128, "--window", 64, "--hop", 32, "--band-gain-db", -120)
        self.export((KEY,), *boundary)
        # Valid mono PCM8, but its sample rate exceeds the PCM32 byte-rate limit.
        rate = 1 << 30
        fmt = struct.pack("<4sIHHIIHH", b"fmt ", 16, 1, 1, rate, rate, 1, 8)
        body = b"WAVE" + fmt + struct.pack("<4sI", b"data", 256) + bytes([128]) * 256
        self.source.write_bytes(b"RIFF" + struct.pack("<I", len(body)) + body)
        plan = json.loads(self.invoke("--inspect"))
        self.assertFalse(plan["band_audio"]["fits_limits"])
        self.invoke(FLAG, self.result, "--features", "new.csv", "--force", code=2)

    def test_no_clobber_aliases_and_group_failure_cleanup(self):
        self.result.write_bytes(b"keep")
        self.invoke(FLAG, self.result, "--band-audio", "new.wav", code=1)
        self.invoke(FLAG, "new.wav", "--audio", self.result, code=1)
        for source in (self.source, self.room):
            self.invoke(*GRID, *self.noise, "--force", FLAG, source, "--audio", self.result, code=1)
        for other in ("audio", "band-audio", "aligned-audio", "noise-profile", "features"):
            with self.subTest(other=other):
                self.invoke(*GRID, *self.noise, "--force", FLAG, self.result,
                            "--" + other, "./" + self.result.name, code=1)
        self.invoke(FLAG, self.result, "--force", "--quiet", "--band-audio", "missing/out", code=1)
        self.source.write_bytes(source_wav(cues((1, 0), (1, 40))))
        self.invoke(FLAG, self.result, "--force", "--copy-cues", "--features", "new.csv", code=1)

    def test_force_compares_inodes_and_replaces_only_the_requested_name(self):
        old = self.root / "other.wav"
        old.write_bytes(b"unrelated")
        for path in (self.source, self.room, old):
            alias = self.root / ("alias " + path.name)
            try:
                os.link(path, alias)
            except (OSError, NotImplementedError) as error:
                self.skipTest(f"hard links unavailable: {error}")
            peer = old if path == old else self.result
            self.invoke(*GRID, *self.noise, "--force", FLAG, alias, "--band-audio", peer, code=1)
        self.invoke(FLAG, alias, "--quiet", "--force")
        self.assertFalse(os.path.samefile(alias, old))
        self.assertEqual(old.read_bytes(), b"unrelated")
        self.split_wav(alias.read_bytes(), 5632)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
