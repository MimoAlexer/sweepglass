"""Reference pair and difference WAV routing, metadata and publication."""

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
LIMIT = (1 << 32) - 1
PAIR = "pair-audio"
DIFF = "difference-audio"
BOTH = (PAIR, DIFF)
N = 5482 - 17
REF_START = 223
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


def prefix(samples, rate, metadata=b""):
    fmt = struct.pack("<4sIHHIIHH", b"fmt ", 16, 1, 1, rate, rate, 1, 8)
    size = 36 + len(metadata) + samples + samples % 2
    return (struct.pack("<4sI4s", b"RIFF", size, b"WAVE") + fmt + metadata
            + struct.pack("<4sI", b"data", samples))


def reference_sample(i):
    return ((73 * i + 3891) % 65536) - 32768


def reference_wav(bad_tail=False):
    # Mono reference ends at the requested interval. Its cue is unrelated
    # to the selection's original markers and must never be propagated.
    n = REF_START + N
    if bad_tail:
        data = b"".join(struct.pack("<d", reference_sample(i) / 32768) for i in range(n - 1))
        data += struct.pack("<Q", 0x7ff0000000000001)
        tag, width = 3, 8
    else:
        data = b"".join(struct.pack("<h", reference_sample(i)) for i in range(n))
        tag, width = 1, 2
    fmt = struct.pack("<4sIHHIIHH", b"fmt ", 16, tag, 1, 8192, 8192 * width, width, width * 8)
    body = b"WAVE" + fmt + struct.pack("<4sI", b"data", len(data)) + data + cues((700, 1001))
    return b"RIFF" + struct.pack("<I", len(body)) + body


class ComparisonAudioCliTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="paired waves ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "take.wav"
        self.source.write_bytes(source_wav())
        self.room = self.root / "room.wav"
        self.room.write_bytes(source_wav(b""))
        self.reference = self.root / "other recording.wav"
        self.reference.write_bytes(reference_wav())
        self.ref = ("--reference", self.reference)
        self.shifted = (*CROP, *self.ref, "--reference-start", REF_START, "--reference-channel", 1)
        self.result = self.root / "prior.wav"
        self.result.write_bytes(b"keep")
        self.noise = ("--noise-file", self.room, "--noise-channel", 1,
                      "--noise-range", "0:4096", "--noise-estimator", "robust",
                      "--noise-factor", .75, "--reduction-db", 24, "--band-gain-db", -6)

    def snapshot(self):
        state = {}
        for path in self.root.iterdir():
            stat = path.lstat()
            data = path.read_bytes() if stat.st_size < (1 << 20) else None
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

    def export(self, names, *args, summary=False):
        with tempfile.TemporaryDirectory(dir=self.root) as folder:
            paths = {name: Path(folder) / name for name in names}
            flags = [item for name, path in paths.items() for item in ("--" + name, path)]
            text = self.invoke(*args, *flags, "--summary" if summary else "--quiet")
            self.assertEqual(set(Path(folder).iterdir()), set(paths.values()))
            data = {name: path.read_bytes() for name, path in paths.items()}
            return (data, text) if summary else data

    def split(self, data, channels, count=N):
        stride = channels * 8
        expected = struct.pack("<4sI4s4sIHHIIHHH4sII4sI", b"RIFF", len(data) - 8, b"WAVE",
                               b"fmt ", 18, 3, channels, 8192, 8192 * stride, stride, 64, 0,
                               b"fact", 4, count, b"data", stride * count)
        self.assertEqual(data[:58], expected)
        end = 58 + stride * count
        self.assertGreaterEqual(len(data), end)
        return data[58:end], data[end:]

    def check_plans(self, *args):
        report = json.loads(self.invoke("--inspect", *args))
        comparison = report["comparison"]
        self.assertEqual(comparison["difference_audio"], report["float_audio"])
        pair = dict(report["float_audio"])
        pair["channels"] = 2
        extra = pair["data_bytes"]
        pair["data_bytes"] += extra
        key = "file_bytes_upper_bound" if "cue_source" in pair else "file_bytes"
        pair[key] += extra
        self.assertEqual(comparison["pair_audio"], pair)
        return comparison

    def test_standalone_order_sign_and_tail(self):
        args = (*self.shifted, "--channel", 1)
        plan = self.check_plans(*args)
        self.assertEqual(plan["start_sample"], REF_START)
        self.assertEqual(plan["end_sample_exclusive"], REF_START + N)
        both = self.export(BOTH, *args, "--fft", 256, "--hop", 256)
        for name in BOTH:
            path = self.root / (name + ".wav")
            status = self.invoke(*args, "--" + name, path)
            self.assertIn(path.name, status)
            self.assertEqual(path.read_bytes(), both[name])
            self.assertEqual(len(both[name]), plan[name.replace("-", "_")]["file_bytes"])
        stereo, tail = self.split(both[PAIR], 2)
        difference, other = self.split(both[DIFF], 1)
        self.assertEqual((tail, other), (b"", b""))
        original = self.source.read_bytes()
        for i in range(N):
            x = struct.unpack_from("<h", original, 44 + (17 + i) * 4)[0] / 32768
            y = reference_sample(REF_START + i) / 32768
            self.assertEqual(struct.unpack_from("<dd", stereo, i * 16), (y, x))
            self.assertEqual(struct.unpack_from("<d", difference, i * 8)[0], (x - y) / 2)
        tiny = self.export(BOTH, *self.ref, "--start-sample", 17, "--end-sample", 18)
        self.assertEqual(self.split(tiny[PAIR], 2, 1)[0][:8], struct.pack("<d", reference_sample(17) / 32768))
        self.split(tiny[DIFF], 1, 1)

    def test_copy_and_all_detection_modes_follow_primary_cues(self):
        for mode in ("copy", *MODES):
            with self.subTest(marker_source=mode):
                controls = ("--copy-cues",) if mode == "copy" else ("--embed-cues", mode, *MODES[mode])
                args = (*GRID, *self.shifted, *controls)
                plan = self.check_plans(*args)
                together = self.export((*BOTH, "float-audio"), *args)
                _, markers = self.split(together["float-audio"], 1)
                self.assertTrue(markers)
                if mode == "copy":
                    self.assertEqual(markers, cues((9, 0), (11, 1007), (72, 5465)))
                for name, channels in ((PAIR, 2), (DIFF, 1)):
                    separate = self.export((name,), *args)[name]
                    self.assertEqual(separate, together[name])
                    self.assertEqual(self.split(separate, channels)[1], markers)
                    size = plan[name.replace("-", "_")]
                    if mode == "copy":
                        self.assertEqual(len(separate), size["file_bytes"])
                    else:
                        self.assertLessEqual(len(separate), size["file_bytes_upper_bound"])

    def test_all_companion_exports_stay_byte_identical(self):
        names = (*PEERS, *WAVS, "float-audio", "residual-audio", "noise-profile",
                 "matrix", "complex-matrix", "npz", "compare", "compare-frames")
        self.assertEqual(len(set(names)), 37)
        args = (*ANALYSIS, *self.shifted, *self.noise, "--copy-cues", "--lag-samples", -5,
                "--max-lag", 11, "--mark-events", "--mark-onsets", "--mark-cues",
                "--reassign", "--reassign-image")
        old, summary = self.export(names, *args, summary=True)
        new, report = self.export((*names, *BOTH), *args, summary=True)
        self.assertEqual(report, summary)
        for name in names:
            self.assertEqual(new[name], old[name], name)
        simple = self.export(BOTH, *self.shifted, "--channel", 1, "--copy-cues")
        for name in BOTH:
            self.assertEqual(new[name], simple[name])

    def test_mono_sources_and_separate_byte_rate_limits(self):
        for rate in (8192, LIMIT // 16, LIMIT // 16 + 1, LIMIT // 8 + 1):
            self.source.write_bytes(prefix(64, rate) + bytes(range(64)))
            self.reference.write_bytes(prefix(64, rate) + bytes(reversed(range(64))))
            plan = json.loads(self.invoke(*self.ref, "--inspect"))
            self.assertIsNone(plan["pair"])
            for name, width in ((PAIR, 16), (DIFF, 8)):
                with self.subTest(rate=rate, kind=name):
                    spec = plan["comparison"][name.replace("-", "_")]
                    fits = width * rate <= LIMIT
                    self.assertIs(spec["fits_limits"], fits)
                    if fits:
                        audio = self.export((name,), *self.ref)[name]
                        self.assertEqual(len(audio), 58 + width * 64)
                    else:
                        for field in ("file_bytes", "data_bytes", "container"):
                            self.assertIsNone(spec[field])
                        self.invoke(*self.ref, "--" + name, self.result, "--force",
                                    "--summary", "--features", "new.csv", code=2)

    def test_invalid_final_reference_sample_preserves_outputs(self):
        self.reference.write_bytes(reference_wav(bad_tail=True))
        opts = (*GRID, *self.shifted, "--allow-float")
        self.check_plans(*opts)
        # The last 89 samples are beyond all complete analysis frames.
        self.export(("compare", "compare-frames", "float-audio"), *opts, summary=True)
        for request in (("--pair-audio", self.result), ("--difference-audio", self.result),
                        ("--pair-audio", self.result, "--difference-audio", "other.wav")):
            error = self.invoke(*opts, *request, "--compare", "new.csv", "--force", "--summary", code=1)
            self.assertIn("sample 5687", error)
            self.assertIn("channel 1", error)
        self.export(BOTH, *GRID, *CROP, *self.ref, "--reference-start", REF_START - 1, "--allow-float")

    def test_invalid_dependencies_and_conflicting_outputs(self):
        help_text = subprocess.check_output([BINARY, "--help"], text=True, timeout=10)
        for name in BOTH:
            flag = "--" + name
            self.assertIn(flag, help_text)
            for args in (
                (flag, "missing-ref"), (*self.ref, flag), (*self.ref, flag, ""),
                (*self.ref, flag, "a", flag, "b"), (*self.ref, flag, "a", "--inspect"),
                (*self.ref, flag, "a", "--max-lag", 3), (*self.ref, flag, "a", "--lag-samples", 3),
                (*self.ref, flag, "a", "--reference-start", 57),
                (*self.ref, flag, "a", "--reference-channel", 2),
                (*self.ref, flag, "a", "--copy-cues", "--embed-cues", "events"),
            ):
                with self.subTest(options=args):
                    self.invoke(*args, code=2)
            self.invoke(*self.ref, flag, self.result, "--audio", "new.wav", code=1)
            for original in (self.reference, self.source):
                self.invoke(*self.ref, flag, original, "--force", "--summary", code=1)
            self.invoke(*self.ref, flag, self.result, "--compare", "./prior.wav", "--force", code=1)
            self.invoke(*self.ref, flag, self.result, "--float-audio", "missing/new", "--force", code=1)
        self.invoke(*self.ref, "--pair-audio", self.result, "--difference-audio", "./prior.wav",
                    "--force", code=1)
        self.invoke(*self.ref, "--pair-audio", self.result, "--force", "--quiet")
        self.split(self.result.read_bytes(), 2, 5632)
        try:
            os.link(self.reference, self.root / "alias.wav")
        except (OSError, NotImplementedError) as error:
            self.skipTest(f"hard links unavailable: {error}")
        self.invoke(*self.ref, "--difference-audio", "alias.wav", "--force", code=1)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
