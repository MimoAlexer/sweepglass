"""Check sorted batch execution against fresh single-file processes."""

import json
import math
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

if __package__:
    from . import test_cli as audio
    from .test_cues import recording
    from .test_loudness_oracle import wav as float_wav
else:
    import test_cli as audio
    from test_cues import recording
    from test_loudness_oracle import wav as float_wav


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
GRID = ["--window-ms", "25", "--hop-ms", "10", "--fft", "auto"]


def mono(values):
    return audio.wav(audio.fmt(16, 1, 8000), audio.pcm(values))


def expand(template, name):
    # A single callback pass preserves literal tokens inside input names.
    parts = {"name": name, "stem": Path(name).stem}
    return re.sub(r"\{(name|stem)\}", lambda match: parts[match[1]], template)


class BatchNumericalTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="sweepglass batch ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.inputs = self.root / "input set #1"
        self.outputs = self.root / "saved reports"
        self.inputs.mkdir()
        self.outputs.mkdir()

    def cli(self, *args, code=0):
        cmd = [BINARY, *args]
        result = subprocess.run(list(map(str, cmd)), cwd=self.root, capture_output=True, timeout=20)
        self.assertEqual(result.returncode, code, (cmd, result.stderr))
        return result.stdout

    def compare(self, sources, templates, *options, failed=()):
        # Create files in reverse order and check the public progress order.
        names = sorted(sources, key=lambda s: s.encode("ascii"))
        for name in reversed(names):
            (self.inputs / name).write_bytes(sources[name])
        targets = []
        for kind, template in templates.items():
            targets.extend(["--" + kind, self.outputs / template])
        report = self.cli("--batch", self.inputs, *options, *targets, code=3 if failed else 0)
        if "--quiet" in options:
            self.assertEqual(report, b"")
        else:
            offsets = [report.index(name.encode("ascii")) for name in names]
            self.assertEqual(offsets, sorted(offsets))
        expected = {expand(pattern, name) for pattern in templates.values() for name in names}
        self.assertEqual({p.name for p in self.outputs.iterdir()}, expected)
        result = {}
        for index, name in enumerate(names):
            paths = {kind: self.root / f"single {index}.{kind}" for kind in templates}
            args = []
            for kind, path in paths.items():
                args.extend(["--" + kind, path])
            self.cli(self.inputs / name, *options, *args, code=3 if name in failed else 0)
            result[name] = {}
            for kind, path in paths.items():
                data = (self.outputs / expand(templates[kind], name)).read_bytes()
                self.assertEqual(data, path.read_bytes(), (name, kind))
                if kind in ("summary-file", "compare-summary"):
                    result[name][kind] = json.loads(data)
        return result

    def test_grid_recomputed_for_every_input_and_template(self):
        tiny = "2 first + short.WaV"
        multi = "Q mix.v2.Rf64"
        cancelled = "a two [1],{stem}.wAV"
        floating = "z.after {name}.{stem}.wAvE"
        stereo = [s for i in range(503) for s in (20*i, -20*i)]
        signal = [.27*math.sin(.3*j) + .11*math.cos(.64*j) for j in range(819)]
        sources = {
            tiny: audio.wav(audio.fmt(8, 1, 44100), audio.pcm(range(-36, 37), 8)),
            multi: recording(None, frames=551, rate=11025, bits=24, channels=3, rf64=True)[0],
            cancelled: audio.wav(audio.fmt(16, 2, 8000), audio.pcm(stereo)),
            floating: float_wav([signal], 16000, True),
        }
        (self.inputs / "unused.wav.bak").write_bytes(b"not audio")
        nested = self.inputs / "subdir.wave"
        nested.mkdir()
        (nested / "nested.wav").write_bytes(b"not audio")
        try:
            (self.inputs / "link.wav").symlink_to("unused.wav.bak")
        except (NotImplementedError, OSError):
            pass  # Creating symlinks requires a privilege on some platforms.
        templates = {"summary-file": "view {stem} + {name} + {stem}.json",
                     "features": "{name}-features.csv", "mel": "{stem}.mel.csv",
                     "complex-matrix": "{name}--{name}.npy", "png": "{stem}.png",
                     "float-audio": "mono {name}.wav"}
        reports = self.compare(sources, templates, *GRID, "--allow-float", "--start-sample", 7,
                               "--mel-bands", 5, "--top", 3)
        grids = {tiny: (44100, 1102, 2048, 441, 66), multi: (11025, 276, 512, 110, 544),
                 cancelled: (8000, 200, 256, 80, 496), floating: (16000, 400, 512, 160, 812)}
        for name, (rate, window, fft, hop, length) in grids.items():
            doc = reports[name]["summary-file"]
            self.assertEqual(doc["sample_rate_hz"], rate)
            self.assertEqual(doc["selection"]["samples"], length)
            self.assertEqual(doc["stft"], dict(window="periodic_hann", bin_hz=rate/fft,
                             window_samples=window, fft=fft, hop=hop,
                             frames=1 + max(0, length-window)//hop,
                             ignored_tail_samples=max(0, length-window) % hop,
                             padded_samples=max(0, window-length)))
        self.assertEqual(reports[cancelled]["summary-file"]["peaks"], [])
        self.assertAlmostEqual(reports[floating]["summary-file"]["signal"]["rms"],
                               math.sqrt(math.fsum(v*v for v in signal[7:])/812))

    def test_quiet_standalone_same_stem_and_distinct_names(self):
        sources = {"same.take.WAVE": mono([0]*12),
                   "same.take.wav": mono([2600, 0, -2600, 0]*118)}
        reports = self.compare(sources, {"summary-file": "{name}.json"}, *GRID, "--quiet")
        self.assertIsNone(reports["same.take.WAVE"]["summary-file"]["signal"]["rms_dbfs"])
        self.assertEqual(reports["same.take.wav"]["summary-file"]["signal"]["zero_samples"], 236)

    def test_threshold_failure_does_not_hide_later_passes(self):
        ref = [(j*53) % 8000 - 4000 for j in range(256)]
        (self.root / "control.wav").write_bytes(mono(ref))
        first, edge, exact = "0 failing.wav", "A boundary.wave", "z exact.WAV"
        inputs = ((first, 83, 1025), (edge, 37, 1024), (exact, 160, 0))
        sources = {}
        for name, n, change in inputs:
            x = ref[5:5+n]
            x[0] += change
            x[-1] -= change
            sources[name] = mono([0]*9 + x)
        templates = {"compare-summary": "{stem}.json", "error-ranges": "{stem}.csv",
                     "difference-audio": "{stem}.wav"}
        reports = self.compare(sources, templates, "--fft", 64, "--window", 30, "--hop", 9,
                               "--reference", "control.wav", "--start-sample", 9,
                               "--reference-start", 5, "--check-error", "0.03125",
                               "--quiet", failed=(first,))
        for name, n, change in inputs:
            doc = reports[name]["compare-summary"]
            self.assertEqual(doc["samples"], n)
            self.assertEqual(doc["changed_samples"], 2 if change else 0)
            self.assertEqual(doc["difference_peak"], change/32768)
            self.assertEqual(doc["exceeded_samples"], 2 if change > 1024 else 0)
            self.assertEqual(doc["last_exceeded_offset"], n-1 if change > 1024 else None)
            self.assertEqual(doc["within_limit"], change <= 1024)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
