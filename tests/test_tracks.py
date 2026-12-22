"""Black-box track association tests using independent, frame-sized PCM signals."""

import csv
import io
import math
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
import wave


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
SIZE, RATE = 128, 8192
BASE = "frame,start_sample,time_s,bin,frequency_hz,amplitude,dbfs,rank".split(",")
FIELDS = BASE + "track_id,point,gap,track_hz,track_amplitude,source".split(",")


def frame(*tones):
    """Each argument is (cycles per frame, peak amplitude). No arguments means silence."""
    return [round(32768 * sum(a * math.cos(math.tau * k * j / SIZE) for k, a in tones))
            for j in range(SIZE)]


def sequence(centers):
    return [sample for k in centers for sample in (frame() if k is None else frame((k, 0.5)))]


def parse(data):
    return csv.DictReader(io.StringIO(data.decode("utf-8")))


class TrackTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="sweepglass tracks ")
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.source = self.root / "signal.wav"

    def write(self, samples, right=None):
        if right is not None:
            self.assertEqual(len(samples), len(right))
            samples = [s for pair in zip(samples, right) for s in pair]
        with wave.open(str(self.source), "wb") as out:
            out.setnchannels(1 if right is None else 2)
            out.setsampwidth(2)
            out.setframerate(RATE)
            out.writeframes(struct.pack(f"<{len(samples)}h", *samples))

    def invoke(self, *args, code=0):
        cmd = [BINARY, self.source, "--fft", SIZE, "--hop", SIZE, *args]
        result = subprocess.run(list(map(str, cmd)), cwd=self.root, timeout=15,
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, code, f"{result.args!r}\n{result.stderr}")
        if code:
            self.assertTrue(result.stderr.strip())

    def read_tracks(self, data):
        reader = parse(data)
        self.assertEqual(reader.fieldnames, FIELDS)
        rows = list(reader)
        order = [(int(r["frame"]), int(r["rank"])) for r in rows]
        self.assertEqual(order, sorted(set(order)))
        last = {}
        for r in rows:
            frame_id, track_id = int(r["frame"]), int(r["track_id"])
            if track_id in last:
                prev, point = last[track_id]
                self.assertGreater(frame_id, prev)
                self.assertEqual(int(r["gap"]), frame_id - prev - 1)
                self.assertEqual(int(r["point"]), point + 1)
            else:
                self.assertEqual(track_id, len(last) + 1)
                self.assertEqual((r["point"], r["gap"]), ("1", "0"))
            last[track_id] = frame_id, int(r["point"])
            self.assertIn(r["source"], ("estimated", "bin"))
            if r["source"] == "bin":
                self.assertEqual(r["track_hz"], r["frequency_hz"])
                self.assertEqual(r["track_amplitude"], r["amplitude"])
        return rows

    def tracks(self, *args):
        with tempfile.TemporaryDirectory(dir=self.root) as folder:
            target = Path(folder) / "tracks.csv"
            self.invoke("--tracks", target, *args)
            return self.read_tracks(target.read_bytes())

    def test_crossing_tones_follow_motion(self):
        # The gap between the two centers never drops below four bins.
        # At the midpoint the tones exchange places between frames.
        up = list(range(13, 42, 4))
        down = up[::-1]
        self.write([s for a, b in zip(up, down) for s in frame((a, .5), (b, .25))])
        rows = self.tracks("--track-step", 5, "--top", 2)
        for track_id, path in [(1, up), (2, down)]:
            track = [r for r in rows if int(r["track_id"]) == track_id]
            self.assertEqual([int(r["bin"]) for r in track], path)
            self.assertEqual([int(r["frame"]) for r in track], list(range(len(path))))

    def test_transient_does_not_steal_an_established_chirp(self):
        # A short side lobe appears in the long window at the crossing.
        # A point-only nearest match can alternate its ID indefinitely with
        # the true falling tone even after the lines separate.
        fixture = Path(__file__).resolve().parents[1] / "examples" / "calls.wav"
        path = self.root / "actual.csv"
        subprocess.run([str(BINARY), str(fixture), "--fft", "1024", "--hop", "80",
                        "--top", "2", "--floor-db", "-35", "--start-s", "1.15",
                        "--end-s", "3.35", "--track-step", "2", "--track-gap", "8",
                        "--tracks", str(path), "--quiet"], check=True, timeout=15)
        with path.open(newline="") as file:
            rows = list(csv.DictReader(file))
        for track, slope, start_hz in [(1, 2640, 600), (2, -2000, 6500)]:
            stable = [row for row in rows if int(row["track_id"]) == track
                      and int(row["frame"]) >= 235]
            self.assertEqual([int(r["frame"]) for r in stable], list(range(235, 428)))
            for row in stable:
                expected = start_hz + slope * (float(row["time_s"]) - 1.05)
                self.assertLessEqual(abs(float(row["track_hz"]) - expected), 15.625 * .51)

    def test_amplitude_rank_inversion_does_not_rename_tracks(self):
        levels = [.625, .4375, .25, .125]
        self.write([s for a, b in zip(levels, levels[::-1]) for s in frame((9, a), (36, b))])
        rows = self.tracks("--top", 2)
        self.assertEqual([int(r["track_id"]) for r in rows], [1, 2, 1, 2, 2, 1, 2, 1])
        for row in rows:
            self.assertEqual(int(row["track_id"]), 1 if int(row["bin"]) == 9 else 2)

    def test_global_assignment_keeps_both_feasible_paths(self):
        # Bin 13 is the closest successor of 12, but is the ONLY
        # successor of 16 within the gate. A greedy match loses a track.
        self.write(frame((12, .5), (16, .25)) + frame((13, .5), (9, .25)))
        rows = self.tracks("--top", 2, "--track-step", 6)
        self.assertEqual([(int(r["bin"]), int(r["track_id"])) for r in rows],
                         [(12, 1), (16, 2), (13, 2), (9, 1)])

    def test_gaps_and_expiration(self):
        self.write(sequence([16, None, None, 16, None, None, None, 16, None, 16]))
        rows = self.tracks("--top", 1)
        self.assertEqual([(int(r["frame"]), int(r["track_id"]), int(r["point"]), int(r["gap"]))
                          for r in rows], [(0, 1, 1, 0), (3, 1, 2, 2), (7, 2, 1, 0), (9, 2, 2, 1)])
        rows = self.tracks("--top", 1, "--track-gap", 0)
        self.assertEqual([int(r["track_id"]) for r in rows], [1, 2, 3, 4])
        self.write(sequence([16] + [None] * 12 + [16] + [None] * 13 + [16]))
        rows = self.tracks("--top", 1, "--track-gap", 12)
        self.assertEqual([int(r["track_id"]) for r in rows], [1, 1, 2])
        self.assertEqual([int(r["gap"]) for r in rows], [0, 12, 0])

    def test_displacement_gate_counts_elapsed_hops(self):
        # Bins 1 and 2 are unrefined, so gate equality is exact.
        for missing, bound, below in [(0, 1, .99999), (1, .5, .49999)]:
            self.write(sequence([1] + [None] * missing + [2]))
            for step, expected in [(bound, [1, 1]), (below, [1, 2])]:
                with self.subTest(gap=missing, step=step):
                    rows = self.tracks("--top", 1, "--track-step", step)
                    self.assertEqual([int(r["track_id"]) for r in rows], expected)
        self.write(sequence([0, 4, 10]))
        self.assertEqual([int(r["track_id"]) for r in self.tracks("--top", 1)], [1, 1, 2])

    def test_gate_uses_estimates_even_without_refine(self):
        # First shift exceeds .18 bin although both estimates round to
        # bin 14. Second shift is within .18 and crosses into bin 15.
        centers = [14.25, 14.45, 14.60]
        self.write(sequence(centers))
        rows = self.tracks("--top", 1, "--track-step", .18, "--track-gap", 0)
        self.assertEqual([int(r["track_id"]) for r in rows], [1, 2, 2])
        self.assertEqual([int(r["bin"]) for r in rows], [14, 14, 15])
        for row, center in zip(rows, centers):
            self.assertEqual(row["source"], "estimated")
            self.assertAlmostEqual(float(row["track_hz"]) * SIZE / RATE, center, delta=.003)
            self.assertAlmostEqual(float(row["track_amplitude"]), .5, delta=.0015)

    def test_peak_exports_unchanged_and_deterministic(self):
        self.write(frame((15.375, .5), (47, .25)) + frame((16.125, .5), (48, .25)))
        tracks, peaks = self.root / "tracks.csv", self.root / "peaks.csv"
        self.invoke("--tracks", tracks, "--top", 2)
        original = tracks.read_bytes()
        rows = self.read_tracks(original)
        self.assertEqual(len(rows), 4)
        for refine in [(), ("--refine",)]:
            args = ("--peaks", peaks, "--top", 2, "--force", *refine)
            self.invoke(*args)
            before = peaks.read_bytes()
            self.invoke(*args, "--tracks", tracks)
            self.assertEqual(peaks.read_bytes(), before)
            self.assertEqual(tracks.read_bytes(), original)
            peak_rows = list(parse(before))
            self.assertEqual([{k: r[k] for k in BASE} for r in rows],
                             [{k: r[k] for k in BASE} for r in peak_rows])
            if refine:
                for track, peak in zip(rows, peak_rows):
                    self.assertEqual(track["track_hz"], peak["estimated_hz"])
                    self.assertEqual(track["track_amplitude"], peak["estimated_amplitude"])

    def test_channel_time_band_floor_and_top(self):
        right = frame((5, .28), (11, .25), (18, .125), (28, .0625), (39, .27))
        self.write(frame((14, .75)) * 5, right * 5)
        args = ("--channel", 2, "--start-s", ".015625", "--end-s", ".0625",
                "--min-hz", 512, "--max-hz", 2048, "--floor-db", -21)
        for top, expected in [(1, [11]), (5, [11, 18])]:
            with self.subTest(top=top):
                rows = self.tracks(*args, "--top", top)
                self.assertEqual([int(r["bin"]) for r in rows], expected * 3)
                self.assertEqual([int(r["start_sample"]) for r in rows[::len(expected)]],
                                 [128, 256, 384])
                for r in rows:
                    self.assertEqual(float(r["time_s"]), (int(r["start_sample"]) + SIZE / 2) / RATE)
        self.assertEqual(self.tracks("--channel", 2, "--min-hz", 2880, "--floor-db", -21), [])

    def test_silence_edges_and_invalid_shapes(self):
        self.write(sequence([None, None, None]))
        self.assertEqual(self.tracks(), [])
        self.write(sequence([0, 1, 63, 64]))
        rows = self.tracks("--top", 1)
        self.assertEqual([int(r["bin"]) for r in rows], [0, 1, 63, 64])
        self.assertEqual([r["source"] for r in rows], ["bin"] * 4)
        broad = [768, 0, -768, 0] * 32
        broad[64] += 24576
        for samples in [broad, frame((16, .5))[:-1]]:
            self.write(samples)
            self.assertEqual([r["source"] for r in self.tracks("--top", 1)], ["bin"])

    def test_all_32_tracks_survive_a_missing_frame(self):
        # Odd-bin tones with alternating signs cancel their shared Hann
        # neighbors. This leaves 32 separate maxima in just 128 samples.
        crowded = frame(*[(2 * j + 1, (-1) ** j / 64) for j in range(32)])
        self.write(crowded + frame() + crowded)
        rows = self.tracks("--top", 32, "--floor-db", -45, "--track-step", ".01",
                           "--track-gap", 1)
        self.assertEqual(len(rows), 64)
        self.assertEqual(sorted(int(r["bin"]) for r in rows[:32]), list(range(1, 64, 2)))
        for first, last in zip(rows[:32], rows[32:]):
            self.assertEqual((first["bin"], first["track_id"]), (last["bin"], last["track_id"]))
            self.assertEqual((last["frame"], last["point"], last["gap"]), ("2", "2", "1"))

    def test_cli_limits_and_required_options(self):
        self.write(sequence([16, 16]))
        for step in (".01", "32768"):
            rows = self.tracks("--track-step", step, "--track-gap", 0, "--top", 32,
                               "--floor-db", -50)
            self.assertEqual([r["track_id"] for r in rows], ["1", "1"])
        invalid = [("--tracks",), ("--tracks", "t", "--tracks", "u"),
                   ("--tracks", "t", "--refine"), ("--tracks", "t", "--top", 33),
                   ("--peaks", "p", "--track-step", 4), ("--peaks", "p", "--track-gap", 2)]
        for value in ("0", "-1", ".009999", "32768.1", "nan", "inf", "4bins"):
            invalid.append(("--tracks", "t", "--track-step", value))
        for value in ("-1", "1.5", "13"):
            invalid.append(("--tracks", "t", "--track-gap", value))
        for args in invalid:
            with self.subTest(args=args):
                self.invoke(*args, code=2)
                self.assertEqual(list(self.root.iterdir()), [self.source])
        self.invoke("--peaks", "p", "--top", 33)

    def test_collisions_and_existing_files(self):
        self.write(sequence([16]))
        original = self.source.read_bytes()
        self.invoke("--tracks", self.source, "--force", code=1)
        self.assertEqual(self.source.read_bytes(), original)
        for option in ("--peaks", "--spectrum", "--features", "--png", "--plot"):
            with self.subTest(option=option):
                self.invoke("--tracks", "shared", option, "./shared", "--force", code=1)
                self.assertEqual(list(self.root.iterdir()), [self.source])
        tracks = self.root / "tracks.csv"
        tracks.write_bytes(b"previous result")
        self.invoke("--tracks", tracks, "--peaks", "fresh.csv", code=1)
        self.assertEqual(tracks.read_bytes(), b"previous result")
        self.assertFalse((self.root / "fresh.csv").exists())


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
