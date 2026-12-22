"""Sample-exact gain renders, speaker layouts, cues and output remeasurement."""

import csv
import io
import json
import math
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest

if __package__:
    from .test_comparison_oracle import pcm
    from .test_float_oracle import RATE, GUID, chunk, ieee
    from .test_program_loudness_oracle import weighted_reference
    from .test_true_peak_oracle import trace
else:
    from test_comparison_oracle import pcm
    from test_float_oracle import RATE, GUID, chunk, ieee
    from test_program_loudness_oracle import weighted_reference
    from test_true_peak_oracle import trace


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
START = 53
N = 6971


def tone(amp, hz, n=N):
    return [amp * math.sin(math.tau * hz * i / RATE) for i in range(n)]


def markers(points):
    if not points:
        return b""
    body = struct.pack("<I", len(points))
    for key, offset in points:
        body += struct.pack("<II4sIII", key, offset, b"data", 0, 0, offset)
    return chunk(b"cue ", body)


def expected_wave(channels, mask, points):
    n, c = len(channels[0]), len(channels)
    fmt = struct.pack("<HHIIHH", 0xfffe if mask else 3, c, RATE, 8*c*RATE, 8*c, 64)
    fmt += (struct.pack("<HHI", 22, 64, mask) + GUID) if mask else b"\0\0"
    interleaved = [v for frame in zip(*channels) for v in frame]
    body = chunk(b"fmt ", fmt) + chunk(b"fact", struct.pack("<I", n))
    body += chunk(b"data", struct.pack(f"<{n*c}d", *interleaved))
    return chunk(b"RIFF", b"WAVE" + body + markers(points))


class NormalizedAudioTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="sweepglass normalized ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def invoke(self, *args, status=0):
        with tempfile.TemporaryDirectory(dir=self.root) as folder:
            cmd = list(map(str, [BINARY, *args, "--quiet", "--allow-float"]))
            proc = subprocess.run(cmd, cwd=folder, capture_output=True, timeout=20)
            self.assertEqual(proc.returncode, status, f"{cmd!r}\n{proc.stderr!r}")
            return {p.name: p.read_bytes() for p in Path(folder).iterdir()}

    def check(self, data, chosen, *, mode="signal", weights=(1,), mask=0, options=(),
              target=-18., ceiling=-1., cues=None, integer=False):
        n = len(data[0])
        src = self.root / "source.wav"
        end = START + n
        full = [[.875] * START + x + [-.875] * 23 for x in data]
        raw = pcm(full) if integer else ieee(full, 64, mask or None)[0]
        bounds = ["--start-sample", START, "--end-sample", end]
        controls, points = [], []
        if cues == "copy":
            original = [(91, START-1), (23, end), (13, START+n//2),
                        (2, START+n//2), (11, START), (8, end+1)]
            raw = chunk(b"RIFF", raw[8:] + markers(original))
            bounds = ["--start-cue", 11, "--end-cue", 23]
            controls = ["--copy-cues"]
            points = [(11, 0), (2, n//2), (13, n//2), (23, n)]
        elif cues == "events":
            controls = ["--embed-cues", "events"]
            points = [(1, 0)]
        src.write_bytes(raw)
        base = [src, *bounds, *options, "--loudness-mode", mode, "--target-lufs", target,
                "--ceiling-dbtp", ceiling]
        base_doc = json.loads(self.invoke(*base, "--loudness", "baseline.json")["baseline.json"])
        before, _ = weighted_reference(chosen, weights, RATE)
        input_peak = max(max(trace(x)) for x in chosen)
        requested = target - before["integrated_lufs"]
        limit = ceiling - 20 * math.log10(input_peak)
        gain = base_doc["gain_plan"]["gain_linear"]
        self.assertTrue(math.isclose(gain, 10**(min(requested, limit)/20), rel_tol=1e-10))
        scaled = [[sample * gain for sample in x] for x in chosen]
        output_mask = mask if mode == "program" else 0
        wanted = expected_wave(scaled, output_mask, points)

        render = [*base, *controls, "--normalized-audio", "result.wav"]
        alone = self.invoke(*render)["result.wav"]
        combined = self.invoke(*render, "--loudness", "actual.json")
        self.assertEqual(combined["result.wav"], alone)
        if alone != wanted:
            mismatch = next((i for i, (a, b) in enumerate(zip(alone, wanted)) if a != b),
                            min(len(alone), len(wanted)))
            self.fail(f"WAV byte {mismatch}: got {alone[mismatch:mismatch+16]!r}, "
                      f"expected {wanted[mismatch:mismatch+16]!r}")
        doc = json.loads(combined["actual.json"])
        actual = doc.pop("normalized_audio")
        self.assertEqual(doc, base_doc)
        self.assertEqual(set(actual), {"channels", "channel_mask", "integrated_lufs", "true_peak_dbtp"})
        self.assertEqual((actual["channels"], actual["channel_mask"]), (len(chosen), output_mask))

        # Re-open the bytes as a separate recording with a fresh origin.
        out = self.root / "normalized.wav"
        out.write_bytes(alone)
        checked = self.invoke(out, "--loudness-mode", mode, "--loudness", "again.json",
                              "--true-peaks", "tp.csv", "--cues", "cues.csv")
        reread = json.loads(checked["again.json"])
        peaks = list(csv.DictReader(io.StringIO(checked["tp.csv"].decode("ascii"))))
        cues_read = list(csv.DictReader(io.StringIO(checked["cues.csv"].decode("ascii"))))
        self.assertEqual([(int(r["cue_id"]), int(r["sample"])) for r in cues_read], points)
        self.assertEqual(actual["integrated_lufs"], reread["integrated_lufs"])
        dbtp = max(float(p["true_peak_dbtp"]) for p in peaks)
        self.assertAlmostEqual(actual["true_peak_dbtp"], dbtp, delta=1e-10)
        self.assertAlmostEqual(dbtp, 20 * math.log10(input_peak * gain), delta=1e-9)
        after, _ = weighted_reference(scaled, weights, RATE)
        self.assertEqual(reread["integrated_blocks"], after["integrated_blocks"])
        self.assertAlmostEqual(actual["integrated_lufs"], after["integrated_lufs"], delta=2e-7)
        return doc, actual, reread

    def test_side_result_regates_after_large_attenuation(self):
        x = [v for amplitude in (.05, .075, .19)
             for v in tone(amplitude, 701, RATE*3//4)]
        doc, measured, reopened = self.check([x, [-v for v in x]], [x], mask=3,
                                             options=("--channel", "side"), target=-67.,
                                             cues="copy")
        self.assertEqual((doc["integrated_blocks"], reopened["integrated_blocks"]), (19, 7))
        self.assertAlmostEqual(doc["gain_plan"]["estimated_lufs"], -67.)
        self.assertGreater(measured["integrated_lufs"], -64.)

    def test_ordered_pair_and_lfe_limited_surround(self):
        # FL, FR, FC, LFE, SL, SR
        x = [tone(a, f) for a, f in ((.14, 421), (.05, 311), (.08, 189),
                                      (0., 0), (.07, 1003), (.22, 978))]
        x[3][6810:6812] = [.93, .93]
        x[5][22] = 2.**-65
        for pair, selected in (("SR,FL", [x[5], x[0]]), ("1,6", [x[0], x[5]])):
            with self.subTest(pair=pair):
                self.check(x, selected, mask=0x60f, mode="pair", weights=[1, 1],
                           options=("--channel", "FC", "--pair", pair), cues="copy")
        doc, measured, _ = self.check(x, x, mask=0x60f, mode="program", target=-10.,
                                      weights=[1, 1, 1, 0, 1.41, 1.41], ceiling=-2.,
                                      options=("--channel", "FR"))
        self.assertTrue(doc["gain_plan"]["peak_limited"])
        self.assertAlmostEqual(measured["true_peak_dbtp"], -2.)

    def test_program_layout_and_integer_input(self):
        x = [round(v * 32768) / 32768 for v in tone(.2, 947)]
        y = [-v for v in x]
        self.check([x], [x], mode="program", mask=4)
        self.check([x, y], [x, y], mode="program", weights=[1, 1], mask=3)
        # Integer PCM has only one representation of zero.
        decoded_y = [round(v * 32768) / 32768 for v in y]
        self.check([x, y], [x, decoded_y], mode="program", weights=[1, 1], integer=True)
        self.check([x, y], [x], integer=True, options=("--channel", 1), cues="events")

    def test_unity_limit_and_nonintegrating_inputs(self):
        x = tone(.2, 997)
        x[6300:] = [0.] * (N - 6300)
        x[6600], x[6700], x[6800] = -1., 1., -0.
        doc, _, _ = self.check([x], [x], target=0., ceiling=0., options=("--channel", 1))
        self.assertEqual(doc["gain_plan"]["gain_linear"], 1.)
        for samples in ([.25] * 50, [0.] * N, tone(1e-6, 911)):
            with self.subTest(samples=len(samples), peak=max(samples)):
                src = self.root / "unusable.wav"
                src.write_bytes(ieee([samples], 64)[0])
                files = self.invoke(src, "--target-lufs", -20, "--normalized-audio", "out.wav",
                                    status=2)
                self.assertNotIn("out.wav", files)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
