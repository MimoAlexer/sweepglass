"""Require folder plans and measurements to match independent CLI JSON."""

import json
import math
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

if __package__:
    from .test_batch_report_oracle import BAD, GOOD, LIMIT, OVER, USAGE, STATUS, recording, unique_keys
    from .test_cues import recording as rf64
    from .test_loudness_oracle import wav
    from .test_summary import invalid_number
else:
    from test_batch_report_oracle import BAD, GOOD, LIMIT, OVER, USAGE, STATUS, recording, unique_keys
    from test_cues import recording as rf64
    from test_loudness_oracle import wav
    from test_summary import invalid_number


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
GRID = ["--allow-float", "--start-sample", 7, "--fft", "auto",
        "--window-ms", "25", "--hop-ms", "10"]


def document(data):
    return json.loads(data.decode("utf-8"), object_pairs_hook=unique_keys,
                      parse_constant=invalid_number)


class BatchStdoutTests(unittest.TestCase):
    def check(self, mode, cases, *, stop=False, compare=False):
        temp = tempfile.TemporaryDirectory(prefix="sweepglass stdout ")
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        folder = root / "take set"
        folder.mkdir()
        ordered = sorted(cases, key=lambda item: item[0])
        for raw, data, _ in reversed(ordered):
            (folder / raw.decode("ascii")).write_bytes(data)
        args = [mode, *GRID]
        if compare:
            (root / "reference.wav").write_bytes(recording())
            args.extend(["--reference", "reference.wav", "--check-error", "0.015625"])

        def run(*options):
            return subprocess.run(list(map(str, [BINARY, *options])), cwd=root,
                                  capture_output=True, timeout=20)

        key = "plan" if mode == "--inspect" else "summary"
        rows, codes = [], []
        for idx, (raw, _, expected) in enumerate(ordered, 1):
            name = raw.decode("ascii")
            single = run(Path(folder.name) / name, *args)
            self.assertEqual(single.returncode, expected, (single.args, single.stderr))
            code = None if stop and any(codes) else single.returncode
            error = value = None
            if code in (0, 3):
                value = document(single.stdout)
                self.assertIsInstance(value, dict)
            elif code in (1, 2):
                first_line = single.stderr.decode("utf-8").splitlines()[0]
                self.assertTrue(first_line.startswith("sweepglass: "))
                error = first_line[len("sweepglass: "):]
                self.assertTrue(error.strip())
            codes.append(code)
            rows.append(dict(index=idx, name=name, status=STATUS[code], exit_code=code,
                             error=error, **{key: value}))

        counts = dict(total=len(codes), ok=codes.count(0), failed=codes.count(1) + codes.count(2),
                      over_tolerance=codes.count(3), skipped=codes.count(None))
        expect = next((code for code in (1, 2, 3) if code in codes), 0)
        version = run("--version").stdout.decode("ascii").strip().split()[-1]
        before = set(root.rglob("*"))
        batch = run("--batch", folder.name, *args, *(["--fail-fast"] if stop else []))
        self.assertEqual(batch.returncode, expect, (batch.args, batch.stderr))
        self.assertEqual(set(root.rglob("*")), before)
        # Reject duplicates, non-finite numbers and any progress text on stdout.
        report = document(batch.stdout)
        self.assertEqual(set(report), {"version", "files", "counts", "exit_code"})
        self.assertEqual(report["version"], version)
        self.assertEqual(report["exit_code"], expect)
        self.assertEqual(report["counts"], counts)
        self.assertEqual(len(report["files"]), len(rows))
        for actual, wanted in zip(report["files"], rows):
            self.assertEqual(actual, wanted, wanted["name"])
            self.assertEqual(json.dumps(actual[key], sort_keys=True),
                             json.dumps(wanted[key], sort_keys=True), wanted["name"])
        return [row[key] for row in report["files"]]

    def test_plans_and_summaries_recompute_per_input(self):
        signal = [.55*math.sin(.43*j) for j in range(617)]
        cases = [(b"Z stereo.WaVe", wav([signal, [-x for x in signal]], 16000, True), 0),
                 (b"v2.odd.RF64", rf64(None, frames=597, rate=11025, rf64=True)[0], 0),
                 (b"1 small.wav", recording(size=112), 0)]
        plans = self.check("--inspect", cases)
        summaries = self.check("--summary", cases)
        grids = [(8000, 200, 256, 80), (16000, 400, 512, 160), (11025, 276, 512, 110)]
        for plan, measurement, (rate, m, n, h) in zip(plans, summaries, grids):
            self.assertEqual(plan["input"]["sample_rate_hz"], rate)
            self.assertEqual(measurement["sample_rate_hz"], rate)
            for doc in (plan, measurement):
                grid = doc["stft"]
                self.assertEqual((grid["window_samples"], grid["fft"], grid["hop"]), (m, n, h))
        self.assertEqual(summaries[0]["stft"]["padded_samples"], 95)
        self.assertEqual(summaries[1]["signal"]["zero_samples"], 610)
        self.assertTrue(summaries[2]["peaks"])

    def test_valid_header_with_undecodable_sample(self):
        damaged = wav([[.25]*20 + [float("nan")] + [.125]*37], 8000, True)
        name = b"02 invalid sample.wav"
        plans = self.check("--inspect", [GOOD, (name, damaged, 0), BAD, LIMIT])
        self.assertEqual(plans[1]["input"]["samples_per_channel"], 58)
        self.assertIsNone(plans[2])
        results = self.check("--summary", [GOOD, (name, damaged, 1), BAD, LIMIT])
        self.assertEqual(results[1:3], [None, None])
        self.assertIsNotNone(results[3])

    def test_first_failure_blocks_the_remaining_plans(self):
        plans = self.check("--inspect", [GOOD, USAGE, BAD, LIMIT], stop=True)
        self.assertIsNotNone(plans[0])
        self.assertEqual(plans[1:], [None, None, None])

    def test_comparison_keeps_summary_on_status_three(self):
        self.check("--summary", [GOOD, OVER, LIMIT], compare=True)
        cases = [GOOD, OVER, USAGE, BAD, LIMIT]
        all_rows = self.check("--summary", cases, compare=True)
        stopped = self.check("--summary", cases, compare=True, stop=True)
        self.assertIsNotNone(stopped[1])
        self.assertEqual(all_rows[:2], stopped[:2])
        self.assertEqual(stopped[2:], [None, None, None])
        self.assertIsNotNone(all_rows[-1])


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
