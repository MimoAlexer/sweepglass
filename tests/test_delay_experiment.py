"""End-to-end check for the reproducible stereo timing experiment."""
import csv
import io
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


class DelayExperimentTests(unittest.TestCase):
    def test_csv_summary_is_complete_and_clean_controls_are_exact(self):
        with tempfile.TemporaryDirectory(prefix="delay sweep results ") as folder:
            process = subprocess.run(
                [sys.executable, "-B", ROOT / "tools/delay_sweep.py", ROOT / "sweepglass", "--csv"],
                cwd=folder, text=True, capture_output=True, check=True, timeout=100)
            self.assertEqual(list(Path(folder).iterdir()), [])
        self.assertEqual(process.stderr, "")
        rows = list(csv.DictReader(io.StringIO(process.stdout)))
        self.assertEqual(len(rows), 54)
        self.assertEqual(sum(int(r["trials"]) for r in rows), 2592)
        indexed = {(int(r["window"]), int(r["max_lag"]), r["case"]): r for r in rows}
        self.assertEqual(len(indexed), len(rows))
        for size in (64, 512, 4096):
            self.assertEqual(indexed[size, 2, "clean"]["in_range"], "0")
            for limit in (12, size // 2):
                for name in ("clean", "near-rail"):
                    row = indexed[size, limit, name]
                    self.assertEqual(row["exact_with_polarity"], "48")
                    self.assertEqual(float(row["mean_abs_error_samples"]), 0)
                self.assertEqual(indexed[size, limit, "unrelated"]["exact_lag"], "")
                self.assertEqual(indexed[size, limit, "period16"]["correct_modulo_period"], "48")
        for row in rows:
            self.assertTrue(0 <= float(row["median_abs_correlation"]) <= 1)
            self.assertLessEqual(float(row["margin_p10"]), float(row["margin_median"]))
            self.assertLessEqual(float(row["margin_median"]), float(row["margin_p90"]))


if __name__ == "__main__":
    unittest.main()
