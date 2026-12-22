"""End-to-end mean compatibility and robust noise estimator checks."""

import csv
import io
import json
import math
from pathlib import Path
import statistics
import struct
import subprocess
import sys
import tempfile
import unittest
import wave


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
FLAG = "--noise-estimator"
ROBUST = (FLAG, "robust")
MEAN = (FLAG, "mean")
GRID = ("--fft", 64, "--hop", 32)
CROP = ("--start-sample", 17, "--end-sample", 1364)
PROFILE = ("--noise-profile", "learn.csv")
FILTER = ("--band-audio", "filtered.wav")
MEAN_HEADER = "bin,frequency_hz,mean_power,rms,rms_dbfs"
ROBUST_HEADER = "bin,frequency_hz,median_block_power,rms,rms_dbfs"


def mono(path, samples):
    with wave.open(str(path), "wb") as out:
        out.setparams((1, 2, 8192, 0, "NONE", "not compressed"))
        out.writeframes(struct.pack(f"<{len(samples)}h", *samples))


def rms_interior(data):
    with wave.open(io.BytesIO(data), "rb") as stream:
        count = stream.getnframes()
        samples = struct.unpack(f"<{count}i", stream.readframes(count))[64:-64]
    return math.sqrt(statistics.mean(x * x for x in samples))


def median_square(values):
    # Blocks are contiguous in acquisition order, before any sorting.
    n = min(31, len(values))
    size, remainder = divmod(len(values), n)
    means = []
    for index in range(n):
        start = index * size + min(index, remainder)
        stop = start + size + (index < remainder)
        means.append(statistics.mean(x * x for x in values[start:stop]))
    return statistics.median(means)


class NoiseRobustCliTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="robust noise ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "target.wav"
        self.room = self.root / "noise.wav"
        self.external = ("--noise-file", self.room)
        mono(self.source, [0, 2200, 0, -2200] * 400)
        # A short, loud burst at the target frequency in an otherwise
        # silent reference. The final 13 samples are an ignored partial hop.
        values = [0] * 4096
        values[1920:2048] = [0, 30000, 0, -30000] * 32
        mono(self.room, values + [32767] * 13)

    def snapshot(self):
        state = {}
        for path in self.root.iterdir():
            stat = path.stat()
            data = path.read_bytes()
            state[path.name] = stat.st_ino, stat.st_size, stat.st_mtime_ns, data
        return state

    def invoke(self, *args, code=0):
        before = self.snapshot() if code or "--inspect" in args else None
        cmd = [BINARY, self.source, *args]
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

    def test_explicit_mean_preserves_every_byte_and_robust_plan_is_additive(self):
        names = ("audio", "band-audio", "noise-profile", "channel-stats", "features",
                 "spectrum", "waveform", "png", "plot")
        for reference in (self.external, ("--noise-range", "100:372")):
            args = (*GRID, *CROP, *reference)
            text = self.invoke(*args, "--inspect")
            self.assertEqual(self.invoke(*args, "--inspect", *MEAN), text)
            plan = json.loads(text)
            self.assertNotIn("estimator", plan["noise_reference"])
            self.assertNotIn("blocks", plan["noise_reference"])
            robust = json.loads(self.invoke(*args, *ROBUST, "--inspect"))
            ref = robust["noise_reference"]
            self.assertEqual(ref.pop("estimator"), "robust")
            self.assertEqual(ref.pop("blocks"), min(31, ref["frames"]))
            self.assertEqual(robust, plan)
            plain = self.export(names, *args)
            self.assertEqual(plain["noise-profile"].splitlines()[0].decode(), MEAN_HEADER)
            self.assertEqual(self.export(names, *args, *MEAN), plain)
            marked = self.export(names, *args, *ROBUST)
            self.assertEqual(marked["noise-profile"].splitlines()[0].decode(), ROBUST_HEADER)
            for key in names:
                if key not in ("band-audio", "noise-profile"):
                    self.assertEqual(marked[key], plain[key], key)

    def test_single_burst_does_not_suppress_the_wanted_tone(self):
        args = (*GRID, *CROP, *self.external)
        names = ("audio", "band-audio", "noise-profile")
        plain = self.export(names, *args)
        robust = self.export(names, *args, *ROBUST)
        rows = list(csv.DictReader(robust["noise-profile"].decode().splitlines()))
        self.assertEqual(len(rows), 33)
        for row in rows:
            self.assertEqual((float(row["median_block_power"]), float(row["rms"]), row["rms_dbfs"]),
                             (0, 0, "-inf"))
        target = rms_interior(plain["audio"])
        self.assertGreater(target, 0)
        self.assertLess(rms_interior(plain["band-audio"]), target * .5)
        self.assertAlmostEqual(rms_interior(robust["band-audio"]) / target, 1, delta=1e-8)
        for control in ("--reduction-db", "--noise-factor"):
            bypass = self.export(("band-audio",), *args, *ROBUST, control, 0)
            self.assertEqual(bypass["band-audio"], plain["audio"])

    def test_balanced_blocks_at_dc_and_nyquist(self):
        # With non-overlapping Hann windows, A+B*(-1)^i has exact endpoint
        # powers 2*A^2/3 and 2*B^2/3 in full-scale units. Independent level
        # sequences ensure the estimator must rank the blocks per bin.
        grid = ("--fft", 64, "--hop", 64, *self.external, *ROBUST)
        for count in (1, 2, 4, 30, 31, 32, 61, 62, 68, 94):
            with self.subTest(frames=count):
                dc = [100 + (i * 4139 + 321) % 11003 for i in range(count)]
                ny = [800 + (i * 2707 + 962) % 12347 for i in range(count)]
                samples = [a + sign * b for a, b in zip(dc, ny) for sign in (1, -1) * 32]
                mono(self.room, samples + [32767] * 63)
                ref = json.loads(self.invoke(*grid, "--inspect"))["noise_reference"]
                self.assertEqual((ref["frames"], ref["blocks"], ref["ignored_tail_samples"]),
                                 (count, min(31, count), 63))
                data = self.export(("noise-profile",), *grid)["noise-profile"]
                rows = list(csv.DictReader(data.decode().splitlines()))
                self.assertEqual(len(rows), 33)
                for k, levels in ((0, dc), (32, ny)):
                    row = rows[k]
                    self.assertEqual(int(row["bin"]), k)
                    power = 2 * median_square(levels) / (3 * 32768**2)
                    self.assertAlmostEqual(float(row["median_block_power"]), power, delta=power * 1e-12)
                    self.assertAlmostEqual(float(row["rms"]), math.sqrt(power), delta=1e-13)
                    self.assertAlmostEqual(float(row["rms_dbfs"]), 10 * math.log10(power), delta=1e-11)

    def test_nonzero_estimate_and_explicit_bypass(self):
        # On an exactly periodic signal all complete windows have the same
        # power. Both estimators should produce the same audible reduction.
        args = (*GRID, *CROP, "--noise-range", "0:1600")
        names = ("audio", "band-audio")
        normal = self.export(names, *args)
        reduced = self.export(names, *args, *ROBUST)
        self.assertEqual(reduced, normal)
        self.assertLess(rms_interior(reduced["band-audio"]), rms_interior(normal["audio"]) * .5)
        for option in ("--noise-factor", "--reduction-db"):
            actual = self.export(("band-audio",), *args, *ROBUST, option, 0)
            self.assertEqual(actual["band-audio"], normal["audio"])

    def test_estimator_requires_a_reference_and_preserves_both_sources(self):
        self.assertIn(FLAG, subprocess.check_output([BINARY, "--help"], text=True, timeout=10))
        for args in (
            ("--inspect", *ROBUST), (*FILTER, *MEAN), (*PROFILE, *ROBUST),
            (*self.external, *FILTER, FLAG), (*self.external, *FILTER, *ROBUST, *MEAN),
            (*self.external, *ROBUST, "--audio", "out.wav"),
            ("--noise-range", "0:256", *MEAN, "--features", "out.csv"),
        ):
            with self.subTest(options=args):
                self.invoke(*GRID, *args, code=2)
        for value in ("", "median", "average", "robustx", "1", "31"):
            self.invoke(*GRID, *self.external, *PROFILE, FLAG, value, code=2)
        prior = self.root / PROFILE[1]
        prior.write_bytes(b"old profile")
        opts = (*GRID, *self.external, *ROBUST, "--quiet")
        self.invoke(*opts, *PROFILE, *FILTER, code=1)
        for path in (self.source, self.room, prior):
            self.invoke(*opts, "--force", *PROFILE, "--band-audio", path, code=1)
        self.invoke(*opts, "--force", *PROFILE, *FILTER)
        self.assertEqual(prior.read_text().splitlines()[0], ROBUST_HEADER)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
