"""Check feature ZIP64 archives with interleaved NPY reads and separate CSVs."""

import ast
import csv
import io
import json
import math
from pathlib import Path
import random
import struct
import subprocess
import sys
import tempfile
import unittest
import zipfile

if __package__:
    from .test_float_oracle import RATE, ieee
    from .test_npz_oracle import unique
else:
    from test_float_oracle import RATE, ieee
    from test_npz_oracle import unique


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
MEMBERS = {"metadata", "lower_hz", "center_hz", "upper_hz", "bins", "features",
           "start_sample", "time_s"}
TYPES = {"<f8": "d", "<u8": "Q", "<u4": "I"}


def csv_rows(path):
    with path.open(encoding="ascii", newline="") as file:
        return list(csv.DictReader(file))


class FeatureArchiveTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="sweepglass features ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.version = subprocess.check_output([BINARY, "--version"], text=True, timeout=10).split()[-1]

    def zip64(self, raw):
        end = len(raw) - 22
        self.assertEqual(raw[end:end+4], b"PK\x05\x06")
        tag, disk, offset, disks = struct.unpack_from("<4sIQI", raw, end-20)
        self.assertEqual((tag, disk, disks), (b"PK\x06\x07", 0, 1))
        tag, size, _, need, _, _, here, total, length, position = struct.unpack_from(
            "<4sQHHIIQQQQ", raw, offset)
        self.assertEqual(tag, b"PK\x06\x06")
        self.assertGreaterEqual(need, 45)
        self.assertEqual((here, total), (len(MEMBERS), len(MEMBERS)))
        self.assertEqual(position + length, offset)
        self.assertEqual(raw[position:position+4], b"PK\x01\x02")
        self.assertEqual(offset + size + 12, end-20)

    def header(self, file, dtype, shape):
        self.assertEqual(file.read(8), b"\x93NUMPY\x01\x00")
        length, = struct.unpack("<H", file.read(2))
        data = file.read(length)
        self.assertEqual(len(data), length)
        self.assertEqual((length + 10) % 16, 0)
        self.assertTrue(data.endswith(b"\n"))
        obj = ast.literal_eval(data.decode("ascii"))
        self.assertEqual(obj, dict(descr=dtype, fortran_order=False, shape=shape))
        self.assertIs(obj["fortran_order"], False)
        self.assertTrue(all(type(d) is int for d in obj["shape"]))

    def vector(self, archive, name, values, dtype="<f8"):
        with archive.open(name + ".npy") as stream:
            self.header(stream, dtype, (len(values),))
            parsed = struct.unpack(f"<{len(values)}{TYPES[dtype]}", stream.read())
        self.assertEqual(parsed, tuple(values), name)

    def compare(self, archive, metadata, starts, mel, static, delta):
        self.assertCountEqual(archive.namelist(), [name + ".npy" for name in MEMBERS])
        self.assertIsNone(archive.testzip())
        for member in archive.infolist():
            self.assertEqual(member.compress_type, zipfile.ZIP_DEFLATED)
            self.assertFalse(member.flag_bits & 1)

        frames = len(starts)
        b, c = metadata["mel_bands"], metadata["mfcc_count"]
        width = b + 3*c
        self.assertEqual((len(mel), len(static), len(delta)), (frames*b, frames, frames))
        times = [(start + metadata["window_samples"]//2) / RATE for start in starts]
        with archive.open("features.npy") as stream:
            self.header(stream, "<f8", (frames, width))
            # Read only part of the first double before jumping around
            # the other members, then resume the original stream.
            lead = stream.read(5)
            with archive.open("metadata.npy") as m:
                raw = m.read()
                hsize = 10 + struct.unpack_from("<H", raw, 8)[0]
                self.header(io.BytesIO(raw), "|u1", (len(raw)-hsize,))
                doc = json.loads(raw[hsize:].decode("utf-8"), object_pairs_hook=unique)
                self.assertEqual({k: doc[k] for k in metadata}, metadata)
            self.vector(archive, "time_s", times)
            self.vector(archive, "bins", [int(r["bins"]) for r in mel[:b]], "<u4")
            for key in ("upper_hz", "lower_hz", "center_hz"):
                self.vector(archive, key, [float(r[key]) for r in mel[:b]])
            self.vector(archive, "start_sample", starts, "<u8")

            layout = struct.Struct(f"<{width}d")
            for frame, start in enumerate(starts):
                row = layout.unpack(lead + stream.read(layout.size - len(lead)))
                lead = b""
                for source in (static[frame], delta[frame], mel[frame*b]):
                    self.assertEqual((int(source["frame"]), int(source["start_sample"])), (frame, start))
                    self.assertAlmostEqual(float(source["time_s"]), times[frame], delta=1e-11)
                expected = [float(r["power"]) for r in mel[frame*b:(frame+1)*b]]
                expected += [float(static[frame][f"c{i}"]) for i in range(c)]
                expected += [float(delta[frame][f"{key}{i}"]) for key in ("d", "dd") for i in range(c)]
                self.assertEqual(row, tuple(expected), frame)
                self.assertTrue(all(math.isfinite(v) for v in row))
            self.assertEqual(stream.read(1), b"")

    def check(self, x, window=32, fft=128, hop=13, *, start=71, first=0, last=None,
              bands=None, count=None, floor=None, radius=None, channel="mix"):
        source = self.root / "audio.wav"
        n = len(x)
        end = start + n
        last = fft//2 if last is None else last
        signal = [.75] * start + x + [-.75] * 53
        data = [signal] if channel == "mix" else [[-v for v in signal], signal]
        source.write_bytes(ieee(data, 64, 3 if channel == "FR" else None)[0])
        base = [BINARY, source, "--quiet", "--allow-float", "--channel", channel,
                "--start-sample", start, "--end-sample", end,
                "--fft", fft, "--window", window, "--hop", hop]
        if first:
            base += ["--min-hz", (first-.25)*RATE / fft]
        if last < fft//2:
            base += ["--max-hz", (last+.25)*RATE / fft]
        for key, value in (("--mel-bands", bands), ("--mfcc-count", count),
                           ("--mfcc-floor-db", floor), ("--delta-radius", radius)):
            if value is not None:
                base += [key, value]

        def run(*args):
            cmd = list(map(str, [*base, *args]))
            proc = subprocess.run(cmd, cwd=self.root, capture_output=True, timeout=25)
            self.assertEqual(proc.returncode, 0, f"{cmd!r}\n{proc.stderr!r}")

        def csv_options(prefix):
            return [v for name in ("mel", "mfcc", "mfcc-deltas")
                    for v in ("--" + name, prefix + name + ".csv")]

        run("--features-npz", "alone.npz")
        run(*csv_options("reference-"))
        run("--features-npz", "joint.npz", *csv_options(""), "--npz", "fft.npz",
            "--matrix", "matrix.npy", "--complex-matrix", "complex.npy",
            "--features", "frame.csv", "--spectrum", "bins.csv", "--phase", "--reassign",
            "--mel-png", "mel.png", "--mel-plot", "mel.svg", "--png", "spectrum.png",
            "--max-width", 2, "--max-height", 3, "--log-frequency", "--reassign-image")
        raw = (self.root / "alone.npz").read_bytes()
        self.assertEqual(raw, (self.root / "joint.npz").read_bytes())
        self.zip64(raw)
        records = []
        for name in ("mel.csv", "mfcc.csv", "mfcc-deltas.csv"):
            reference = self.root / ("reference-" + name)
            self.assertEqual(reference.read_bytes(), (self.root / name).read_bytes())
            records.append(csv_rows(reference))

        starts = list(range(start, max(start + 1, end - window + 1), hop))
        b = bands or 40
        metadata = dict(version=self.version, sample_rate_hz=RATE, fft=fft,
                        window_samples=window, hop=hop, frames=len(starts), channel=channel,
                        start_sample=start, end_sample_exclusive=end, first_bin=first,
                        last_bin=last, mel_bands=b, mfcc_count=count or min(13, b),
                        mfcc_floor_db=-100 if floor is None else floor, delta_radius=radius or 2)
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            self.compare(archive, metadata, starts, *records)
            with zipfile.ZipFile(self.root / "fft.npz") as spectral:
                for axis in ("start_sample.npy", "time_s.npy"):
                    self.assertEqual(spectral.read(axis), archive.read(axis))

    def test_defaults_nonzero_start_and_omitted_tail(self):
        x = [.68 * math.cos(.12*i + .007*i*i) for i in range(196)]
        self.check(x, channel="side")

    def test_minimum_width_single_padded_window(self):
        self.check([.25, -.5, .75], 64, 128, 7, first=9, last=10, bands=1,
                   floor=-240., start=0, radius=1)

    def test_full_width_crosses_multiple_blocks(self):
        rng = random.Random(171)
        x = [rng.uniform(-.71, .71) for _ in range(377)]
        self.check(x, 64, 256, 17, channel="FR", first=3, last=117,
                   bands=256, count=256, floor=-84.125, radius=16)

    def test_sparse_bank_trimmed_coefficients_and_silent_frames(self):
        x = [0.] * 41 + [.35, -.75, .01] * 51 + [0.] * 49
        self.check(x, 16, 32, 6, first=3, last=12, start=155,
                   channel="2", bands=23, count=4, floor=-51.375, radius=3)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
