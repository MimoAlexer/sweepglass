"""Independent RIFF/RF64 cue fixtures and sample-accurate crop checks."""

import csv
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
import wave


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
UINT32 = 0xffffffff
HEADER = "cue_id,sample,time_s,selection_sample,selection_time_s,position".split(",")
# (ID, sample frame, raw playlist position). Several IDs share a frame.
POINTS = [(23, 221, 81), (9, 45, 0), (4, 257, 2), (8, 220, 32),
          (UINT32, 221, 1), (0, 45, UINT32), (21, 44, 5), (2, 0, 47),
          (17, 46, 22), (6, 130, 420), (7, 222, 14), (5, 256, 0)]


def chunk(tag, body, sentinel=False):
    return (tag + struct.pack("<I", UINT32 if sentinel else len(body))
            + body + (b"\x00" if len(body) % 2 else b""))


def recording(points, *, frames=257, rate=44100, bits=24, channels=3, rf64=False,
              after=True, table=False):
    width = bits // 8
    stride = width * channels
    fmt = struct.pack("<HHIIHH", 0xfffe if channels > 2 else 1, channels, rate,
                      rate * stride, stride, bits)
    if channels > 2:
        fmt += struct.pack("<HHI", 22, bits, 0)
        fmt += bytes.fromhex("01000000 0000 1000 8000 00aa00389b71")
    pcm = bytes((29 * i + 121 * (i // 19) + 117) % 256 for i in range(frames * stride))
    data = chunk(b"data", pcm, rf64)
    cues = entry = b""
    if points is not None:
        body = struct.pack("<I", len(points)) + b"".join(
            struct.pack("<II4sIII", cid, pos, b"data", 0, 0, sample)
            for cid, sample, pos in points)
        cues = chunk(b"cue ", body, table)
        if table:
            entry = struct.pack("<4sQ", b"cue ", len(body))
    first, last = (data, cues) if after else (cues, data)
    chunks = (chunk(b"JUNK", b"abc") + chunk(b"fmt ", fmt) + first
              + chunk(b"misc", b"12345") + last + chunk(b"junk", b"!"))
    if rf64:
        riff_size = 4 + 8 + 28 + len(entry) + len(chunks)
        ds64 = struct.pack("<QQQI", riff_size, len(pcm), frames, int(table)) + entry
        wav = b"RF64\xff\xff\xff\xffWAVE" + chunk(b"ds64", ds64) + chunks
    else:
        wav = b"RIFF" + struct.pack("<I", len(chunks) + 4) + b"WAVE" + chunks

    # Select the last channel and convert it to signed PCM32 without using the CLI.
    def sample(i):
        raw = pcm[(i + 1) * stride - width:(i + 1) * stride]
        code = raw[0] - 128 if bits == 8 else int.from_bytes(raw, "little", signed=True)
        return code << (32 - bits)

    return wav, [sample(i) for i in range(frames)]


class CueTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="sweepglass cues ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / "markers.wav"
        self.csv = self.root / "markers.csv"

    def invoke(self, *args):
        cmd = [BINARY, self.source, *args]
        proc = subprocess.run(list(map(str, cmd)), cwd=self.root, timeout=20, capture_output=True)
        self.assertEqual(proc.returncode, 0, f"{proc.args!r}\n{proc.stderr!r}")
        return proc.stdout

    def inspect_table(self, points, start, end, rate, options):
        visible = sorted((s, cid, pos) for cid, s, pos in points if start <= s <= end)
        plan = json.loads(self.invoke("--inspect", *options))
        self.assertEqual(plan["input"]["cue_count"], len(points))
        self.assertEqual(plan["csv"]["cue_rows"], len(visible))
        self.assertEqual(plan["selection"]["start_sample"], start)
        self.assertEqual(plan["selection"]["end_sample_exclusive"], end)
        self.invoke("--quiet", "--force", "--cues", self.csv, *options)
        with self.csv.open(encoding="ascii", newline="") as file:
            reader = csv.DictReader(file)
            self.assertEqual(reader.fieldnames, HEADER)
            rows = list(reader)
        self.assertEqual(len(rows), len(visible))
        for row, (sample, cid, position) in zip(rows, visible):
            self.assertEqual((int(row["sample"]), int(row["cue_id"]), int(row["position"]),
                              int(row["selection_sample"])), (sample, cid, position, sample - start))
            self.assertAlmostEqual(float(row["time_s"]), sample / rate, delta=1e-14)
            self.assertAlmostEqual(float(row["selection_time_s"]), (sample - start) / rate, delta=1e-14)
        return self.csv.read_bytes()

    def compare(self, start, end, *bounds, channels=3, rate=44100, **kwargs):
        source, channel = recording(POINTS, rate=rate, channels=channels, **kwargs)
        self.source.write_bytes(source)
        settings = ("--fft", 64, "--window", 32, "--hop", 11, "--channel", channels)
        by_sample = ("--start-sample", start, "--end-sample", end)
        markers = self.inspect_table(POINTS, start, end, rate, bounds)
        files = {flag: self.root / name for flag, name in (
            ("--audio", "clip.wav"), ("--features", "frames.csv"),
            ("--spectrum", "bins.csv"), ("--png", "gram.png"))}
        outputs = [arg for pair in files.items() for arg in pair]
        refs = {k: path.with_name('ref-' + path.name) for k, path in files.items()}
        reference_outputs = [arg for pair in refs.items() for arg in pair]
        self.invoke("--quiet", "--force", *settings, *by_sample, "--cues", self.csv, *reference_outputs)
        self.assertEqual(self.csv.read_bytes(), markers)
        expected = {k: path.read_bytes() for k, path in refs.items()}
        # Resolve the crop even when no cue table is requested.
        self.invoke("--quiet", "--force", *settings, *bounds, *outputs)
        for key, path in files.items():
            self.assertEqual(path.read_bytes(), expected[key], key)
        with wave.open(str(files["--audio"]), "rb") as clip:
            self.assertEqual((clip.getnchannels(), clip.getsampwidth(), clip.getframerate(),
                              clip.getnframes()), (1, 4, rate, end - start))
            self.assertEqual(clip.readframes(end - start),
                             struct.pack(f"<{end - start}i", *channel[start:end]))
        self.assertEqual(self.source.read_bytes(), source)

    def test_complete_table_zero_and_eof_markers(self):
        self.source.write_bytes(recording(POINTS)[0])
        self.inspect_table(POINTS, 0, 257, 44100, ())
        self.compare(0, 257, "--start-cue", 2, "--end-cue", 4)
        self.compare(256, 257, "--start-cue", 5, "--end-cue", 4, bits=8, channels=1)

    def test_unsigned_ids_equal_offsets_and_interleaved_pcm(self):
        for bits, channels, after in [(8, 1, True), (16, 2, False), (24, 3, True), (32, 6, False)]:
            with self.subTest(bits=bits, channels=channels):
                self.compare(45, 221, "--start-cue", 0, "--end-cue", UINT32, bits=bits,
                             channels=channels, after=after)

    def test_one_sided_bounds_and_reversed_option_order(self):
        self.compare(45, 257, "--start-cue", 9)
        self.compare(0, 221, "--end-cue", UINT32)
        self.compare(45, 46, "--end-cue", 17, "--start-cue", 0, after=False)
        self.compare(221, 257, "--start-cue", UINT32, rate=11003)

    def test_cue_table_with_time_and_sample_selections(self):
        # 44.1 and 220.5 sample instants round up to the next sample.
        self.compare(45, 221, "--start-s", ".001", "--end-s", ".005")
        self.source.write_bytes(recording(POINTS)[0])
        self.inspect_table(POINTS, 131, 219, 44100, ("--start-sample", 131, "--end-sample", 219))

    def test_rf64_ordinary_and_ds64_sized_cues(self):
        for table in (False, True):
            for after in (False, True):
                with self.subTest(table=table, after=after):
                    self.compare(45, 221, "--end-cue", 23, "--start-cue", 9,
                                 rf64=True, table=table, after=after)

    def test_absent_and_empty_cue_chunks(self):
        for points in (None, []):
            with self.subTest(points=points):
                self.source.write_bytes(recording(points)[0])
                self.inspect_table([], 0, 257, 44100, ())

    def test_maximum_count_and_small_visible_subset(self):
        points = [(UINT32 - i, i % 257, i) for i in range(65536)]
        self.source.write_bytes(recording(points, after=False)[0])
        self.inspect_table(points, 255, 256, 44100,
                           ("--start-cue", UINT32 - 255, "--end-cue", UINT32 - 256))


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
