"""Error range starts and first exact peak samples embedded in WAV exports."""

import csv
import io
import math
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest

if __package__:
    from .test_comparison_oracle import pcm
    from .test_error_ranges_oracle import oracle
    from .test_float_oracle import RATE, ieee, pcm32
else:
    from test_comparison_oracle import pcm
    from test_error_ranges_oracle import oracle
    from test_float_oracle import RATE, ieee, pcm32


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
KINDS = ("audio", "band-audio", "residual-audio", "aligned-audio",
         "float-audio", "pair-audio", "difference-audio")


def packed(code, values):
    return struct.pack(f"<{len(values)}{code}", *values)


class ErrorCueTests(unittest.TestCase):
    def parse(self, raw, frames, channels, floating, payload, points):
        self.assertEqual(struct.unpack_from("<4sI4s", raw), (b"RIFF", len(raw) - 8, b"WAVE"))
        chunks, pos = {}, 12
        while pos < len(raw):
            key, size = struct.unpack_from("<4sI", raw, pos)
            self.assertNotIn(key, chunks)
            self.assertLessEqual(pos + 8 + size, len(raw))
            chunks[key] = raw[pos + 8:pos + 8 + size]
            pos += 8 + size + size % 2
        self.assertEqual(pos, len(raw))
        names = [b"fmt ", b"fact", b"data"] if floating else [b"fmt ", b"data"]
        self.assertEqual(list(chunks), names + ([b"cue "] if points else []))
        self.assertEqual(struct.unpack_from("<HHI", chunks[b"fmt "]),
                         (3 if floating else 1, channels, RATE))
        if floating:
            self.assertEqual(struct.unpack("<I", chunks[b"fact"]), (frames,))
        self.assertEqual(chunks[b"data"], payload)
        if points:
            data = chunks[b"cue "]
            self.assertEqual(struct.unpack_from("<I", data)[0], len(points))
            self.assertEqual(list(struct.iter_unpack("<II4sIII", data[4:])),
                             [(key, t, b"data", 0, 0, t) for key, t in points])

    def check(self, a, b, *, limit=None, gap=None, lag=0, kinds=KINDS, fp=False):
        temp = tempfile.TemporaryDirectory(prefix="sweepglass error cues ")
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        start, origin, n = 35, 13, len(b)
        self.assertEqual(len(a), n)
        left = [((i * 17) % 101 - 50) / 64 for i in range(n)]
        source = [[.75] * start + x + [-.75] * 8 for x in (left, b)]
        other = [-.5] * origin + a + [.625] * 15
        (root / "input.wav").write_bytes(ieee(source, 64)[0] if fp else pcm(source))
        (root / "ref.wav").write_bytes(ieee([other, [.5] * len(other)], 64, 3)[0])
        args = [BINARY, root / "input.wav", "--allow-float", "--quiet",
                "--reference", root / "ref.wav", "--reference-channel", "FL",
                "--channel", 2, "--start-sample", start, "--end-sample", start + n,
                "--reference-start", origin, "--fft", 64, "--window", 32, "--hop", 13]
        if "aligned-audio" in kinds:
            args.extend(["--lag-samples", lag])
        if gap is not None:
            args.extend(["--error-gap", gap])
        args.extend(x for kind in kinds for x in ("--" + kind, kind + ".wav"))
        expected, _, _ = oracle(a, b, limit or 0., gap or 0, start, origin, RATE)
        report = [] if limit is None else ["--error-limit", limit]

        def run(*opts, status=0):
            path = Path(tempfile.mkdtemp(dir=root))
            cmd = list(map(str, [*args, *opts]))
            proc = subprocess.run(cmd, cwd=path, capture_output=True, timeout=20)
            self.assertEqual(proc.returncode, status, f"{cmd!r}\n{proc.stderr!r}")
            return {p.name: p.read_bytes() for p in path.iterdir()}

        standalone = run(*report, "--error-ranges", "ranges.csv")
        rows = list(csv.reader(io.StringIO(standalone["ranges.csv"].decode("ascii"))))[1:]
        self.assertEqual([row[:-1] for row in rows], [list(map(str, row[:-1])) for row in expected])
        self.assertEqual([float(row[-1]) for row in rows], [row[-1] for row in expected])

        lo, hi = max(0, -lag), n - max(0, lag)
        codes = packed("i", list(map(pcm32, b)))
        payloads = {
            "audio": codes, "band-audio": codes, "residual-audio": bytes(4 * n),
            "aligned-audio": packed("i", [pcm32(x) for i in range(lo, hi)
                                          for x in (left[i], b[i + lag])]),
            "float-audio": packed("d", b),
            "pair-audio": packed("d", [x for pair in zip(a, b) for x in pair]),
            "difference-audio": packed("d", [(x - r) / 2 for r, x in zip(a, b)]),
        }
        seen = {}
        for mode, column in (("errors", 1), ("error-peaks", 9)):
            routed = run(*report, "--embed-cues", mode)
            combined = run("--embed-cues", mode, "--check-error", limit or 0.,
                           "--error-ranges", "ranges.csv", status=3 if rows else 0)
            self.assertEqual(combined.pop("ranges.csv"), standalone["ranges.csv"])
            self.assertEqual(routed, combined)
            for kind in kinds:
                name = kind + ".wav"
                first, stop = (lo, hi) if kind == "aligned-audio" else (0, n)
                points = [(key, pos - first) for key, pos in
                          ((r[0], r[column] - start) for r in expected) if first <= pos <= stop]
                channels = 2 if kind in ("pair-audio", "aligned-audio") else 1
                floating = kind in ("float-audio", "pair-audio", "difference-audio")
                self.parse(routed[name], stop - first, channels, floating, payloads[kind], points)
                self.parse(standalone[name], stop - first, channels, floating, payloads[kind], [])
                if not points:
                    self.assertEqual(standalone[name], routed[name])
                seen[mode, kind] = points
        return seen

    def test_signed_alignment_offsets_and_selection_tail(self):
        a = [(i % 11 - 5) / 128 for i in range(113)]
        b = a.copy()
        for i, delta in ((0, .25), (1, -.5), (2, .125), (3, .5),
                         (9, .25), (11, .5), (13, -.5),
                         (34, -.25), (36, -.75), (37, .75),
                         (89, .25), (90, .25), (91, .5),
                         (102, -.5), (103, .75), (109, .25), (111, .5), (112, -.75)):
            b[i] += delta
        for lag in (-11, 11):
            with self.subTest(lag=lag):
                seen = self.check(a, b, limit=.125, gap=1, lag=lag)
                self.assertEqual(seen["errors", "pair-audio"][-1], (6, 109))
                self.assertEqual(seen["error-peaks", "difference-audio"][-1], (6, 112))
                if lag < 0:
                    self.assertEqual(seen["errors", "aligned-audio"][0], (3, 23))
                    self.assertEqual(seen["error-peaks", "aligned-audio"][0], (2, 0))
                else:
                    self.assertEqual(seen["errors", "aligned-audio"][-1], (5, 102))
                    self.assertEqual(seen["error-peaks", "aligned-audio"][-1], (4, 91))

    def test_rounded_ties_keep_first_exact_maximum(self):
        # All differences round to magnitude 1. The reference contains
        # subnormal samples that determine the true violations and peaks.
        t = math.ulp(0.)
        a = [0., -t, -2*t, -2*t, 0., t, -t, t, 2*t, -t, 0.]
        b = [1.] * 6 + [-1.] * 5
        for kind in ("pair-audio", "difference-audio"):
            with self.subTest(kind=kind):
                seen = self.check(a, b, limit=1., fp=True, kinds=(kind,))
                self.assertEqual(seen["errors", kind], [(1, 1), (2, 7)])
                self.assertEqual(seen["error-peaks", kind], [(1, 2), (2, 8)])

    def test_default_limits_single_sample_and_no_surviving_cue(self):
        solo = self.check([0.], [.25], kinds=("audio",))
        self.assertEqual(solo["error-peaks", "audio"], [(1, 0)])
        self.check([.5] * 51, [.625] * 51, limit=.125)
        clipped = self.check([0.] * 16, [.125, .25] + [0.] * 14,
                             lag=-4, kinds=("aligned-audio",))
        self.assertEqual(clipped["errors", "aligned-audio"], [])
        self.assertEqual(clipped["error-peaks", "aligned-audio"], [])


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
