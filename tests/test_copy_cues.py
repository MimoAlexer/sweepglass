"""Check exact RIFF bytes and public cue re-import after PCM32 clip export."""

import csv
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
RATE = 11003
MAX_ID = (1 << 32) - 1
LEFT = [((i * 17891) % 65536) - 32768 for i in range(97)]
RIGHT = [((i * 31607 + 173) % 65536) - 32768 for i in range(97)]
RIGHT[19] = -32768
# Shuffled (ID, sample) pairs. Both signs of a seven-sample lag put repeated
# markers on the aligned clip's endpoints. Playlist positions are unrelated.
POINTS = [(MAX_ID, 84), (55, 77), (8, 19), (34, 85), (23, 12), (43, 78),
          (60, 0), (16, 18), (69, 97), (6, 84), (0, 12), (9, 77), (4, 19),
          (41, 11), (29, 13), (3, 76), (100, 20), (10, 83), (5, 52)]
ALL = ("audio", "band-audio", "aligned-audio")


def chunk(tag, payload):
    return tag + struct.pack("<I", len(payload)) + payload + b"\0" * (len(payload) % 2)


def recording(points, rf64):
    fmt = chunk(b"fmt ", struct.pack("<HHIIHH", 1, 2, RATE, RATE * 4, 4, 16))
    pcm = b"".join(struct.pack("<hh", a, b) for a, b in zip(LEFT, RIGHT))
    cues = b""
    if points is not None:
        entries = b"".join(struct.pack("<II4sIII", key, MAX_ID - j, b"data", 0, 0, sample)
                           for j, (key, sample) in enumerate(points))
        cues = chunk(b"cue ", struct.pack("<I", len(points)) + entries)
    junk = chunk(b"JUNK", b"abc")
    if rf64:
        rest = fmt + b"data\xff\xff\xff\xff" + pcm + junk + cues
        ds64 = struct.pack("<QQQI", 40 + len(rest), len(pcm), len(LEFT), 0)
        return b"RF64\xff\xff\xff\xffWAVE" + chunk(b"ds64", ds64) + rest
    return chunk(b"RIFF", b"WAVE" + fmt + cues + junk + chunk(b"data", pcm))


def expected_wav(channels, pcm, markers):
    stride = channels * 4
    body = struct.pack("<4s4sIHHIIHH4sI", b"WAVE", b"fmt ", 16, 1, channels,
                       RATE, RATE * stride, stride, 32, b"data", len(pcm)) + pcm
    if markers:
        body += struct.pack("<4sII", b"cue ", 4 + len(markers) * 24, len(markers))
        for offset, key in markers:
            body += struct.pack("<II4sIII", key, offset, b"data", 0, 0, offset)
    return b"RIFF" + struct.pack("<I", len(body)) + body


class CopyCueTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="sweepglass copy cues ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / "source.wav"

    def run_cli(self, source, *args):
        cmd = [BINARY, source, "--force", "--quiet", *args]
        proc = subprocess.run(list(map(str, cmd)), cwd=self.root, capture_output=True, timeout=15)
        self.assertEqual(proc.returncode, 0, f"{proc.args!r}\n{proc.stderr!r}")

    def reimport(self, path, markers):
        table = path.with_suffix(".csv")
        self.run_cli(path, "--cues", table)
        with table.open(newline="", encoding="ascii") as file:
            reader = csv.DictReader(file)
            self.assertEqual(reader.fieldnames, ["cue_id", "sample", "time_s", "selection_sample",
                                                 "selection_time_s", "position"])
            rows = list(reader)
        self.assertEqual(len(rows), len(markers))
        for row, (offset, key) in zip(rows, markers):
            self.assertEqual(tuple(int(row[k]) for k in
                                   ("cue_id", "sample", "selection_sample", "position")),
                             (key, offset, offset, offset))
            for field in ("time_s", "selection_time_s"):
                self.assertEqual(float(row[field]), offset / RATE)

    def check(self, first, end, *, lag=0, invert=False, by_id=False, points=POINTS,
              kinds=ALL, rf64=False, filtered=False):
        source = recording(points, rf64)
        self.source.write_bytes(source)
        settings = ["--window", 32, "--fft", 64, "--hop", 7, "--channel", 2]
        if "aligned-audio" in kinds:
            settings += ["--lag-samples", lag]
            if invert:
                settings += ["--invert-right"]
        if filtered:
            settings += ["--min-hz", 400, "--max-hz", 2200, "--band-gain-db", -3.25]
        indices = ("--start-sample", first, "--end-sample", end)
        bounds = ("--start-cue", 0, "--end-cue", MAX_ID) if by_id else indices
        old = {kind: self.root / ("plain-" + kind + ".wav") for kind in kinds}
        new = {kind: self.root / ("copy-" + kind + ".wav") for kind in kinds}

        def outputs(files):
            return [v for kind, path in files.items() for v in ("--" + kind, path)]

        self.run_cli(self.source, *settings, *indices, *outputs(old))
        self.run_cli(self.source, *settings, *bounds, "--copy-cues", *outputs(new))
        self.assertEqual(self.source.read_bytes(), source)
        mono = b"".join(struct.pack("<i", code << 16) for code in RIGHT[first:end])
        for kind in kinds:
            start, stop = first, end
            channels = 1
            plain = old[kind].read_bytes()
            if kind == "aligned-audio":
                start, stop = first + max(0, -lag), end - max(0, lag)
                channels = 2
                sign = -1 if invert else 1
                pcm = b"".join(struct.pack("<ii", LEFT[t] << 16,
                                           min(2147483647, sign * RIGHT[t + lag] << 16))
                               for t in range(start, stop))
            elif kind == "band-audio" and filtered:
                pcm = plain[44:]
                self.assertNotEqual(pcm, mono)
                self.assertTrue(any(pcm))
            else:
                pcm = mono
            self.assertEqual(len(pcm), (stop - start) * channels * 4)
            markers = sorted((s - start, key) for key, s in (points or []) if start <= s <= stop)
            self.assertEqual(plain, expected_wav(channels, pcm, []), kind)
            actual = new[kind].read_bytes()
            self.assertEqual(actual, expected_wav(channels, pcm, markers), kind)
            if not markers:
                self.assertEqual(actual, plain)
            self.reimport(new[kind], markers)

    def test_both_lag_signs_with_shared_id_bounds_and_filtered_band(self):
        for lag in (-7, 7):
            with self.subTest(lag=lag):
                self.check(12, 84, lag=lag, invert=True, by_id=True, filtered=True)

    def test_rf64_input_and_untrimmed_eof(self):
        self.check(0, len(LEFT), rf64=True)

    def test_individual_mono_writers_preserve_one_sample_endpoints(self):
        for kind in ("audio", "band-audio"):
            with self.subTest(kind=kind):
                self.check(12, 13, kinds=(kind,))

    def test_one_frame_alignment_rebases_against_left_only(self):
        for lag in (-71, 71):
            with self.subTest(lag=lag):
                self.check(12, 84, lag=lag, rf64=True, kinds=("aligned-audio",))

    def test_absent_empty_and_outside_markers_keep_legacy_bytes(self):
        for points in (None, [], POINTS):
            with self.subTest(count=None if points is None else len(points)):
                self.check(25, 48, lag=-2, points=points)

    def test_aligned_crop_can_drop_every_marker_while_mono_keeps_one(self):
        self.check(20, 48, lag=-4)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
