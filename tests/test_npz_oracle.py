"""Read Sweepglass NPZs with the standard library and verify their numerical axes."""

import ast
import cmath
import errno
import json
import math
import os
from pathlib import Path
import random
import struct
import subprocess
import sys
import tempfile
import unittest
import wave
import zipfile


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
RATE = 11003
AXES = {"start_sample.npy": "<u8", "time_s.npy": "<f8",
        "bin.npy": "<u4", "frequency_hz.npy": "<f8"}
MEMBERS = set(AXES) | {"spectrum.npy", "metadata.npy"}


def unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate metadata key")
    return result


def chunk(tag, data):
    return tag + struct.pack("<I", len(data)) + data + bytes(len(data) % 2)


class NpzTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="sweepglass archive ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / "recording.wav"

    def archive(self, path):
        with zipfile.ZipFile(path) as z:
            self.assertCountEqual(z.namelist(), MEMBERS)
            self.assertIsNone(z.testzip())
            for entry in z.infolist():
                self.assertEqual(entry.compress_type, zipfile.ZIP_DEFLATED)
                self.assertEqual(entry.flag_bits & 1, 0)
            return {name: z.read(name) for name in MEMBERS}

    def payload(self, array, dtype, shape):
        self.assertEqual(array[:8], b"\x93NUMPY\x01\x00")
        header_bytes, = struct.unpack_from("<H", array, 8)
        self.assertEqual(10 + header_bytes, 128)
        self.assertEqual(array[127:128], b"\n")
        header = ast.literal_eval(array[10:128].decode("ascii"))
        self.assertEqual(header, {"descr": dtype, "fortran_order": False, "shape": shape})
        self.assertIs(header["fortran_order"], False)
        self.assertTrue(all(type(d) is int for d in header["shape"]))
        self.assertEqual(len(array), 128 + math.prod(shape) * int(dtype[2:]))
        return array[128:]

    def verify(self, x, *, start=0, m=32, n=64, hop=11, band=None, label="mix", flags=()):
        end = start + len(x)
        first, last = band or (0, n // 2)
        starts = list(range(start, max(start + 1, end - m + 1), hop))
        bins = list(range(first, last + 1))
        frames, count = len(starts), len(bins)
        settings = [BINARY, self.source, "--quiet", "--force", "--window", m, "--fft", n,
                    "--hop", hop, "--start-sample", start, "--end-sample", end, *flags]
        if band:
            settings.extend(["--min-hz", first * RATE / n, "--max-hz", last * RATE / n])

        def run(*args):
            result = subprocess.run(list(map(str, [*settings, *args])), cwd=self.root,
                                    capture_output=True, timeout=20)
            self.assertEqual(result.returncode, 0, f"{result.args!r}\n{result.stderr!r}")

        archive = self.root / "standalone.npz"
        combined = self.root / "combined.npz"
        reference = self.root / "complex.npy"
        run("--npz", archive)
        arrays = self.archive(archive)
        run("--complex-matrix", reference)
        self.assertEqual(arrays["spectrum.npy"], reference.read_bytes())
        run("--npz", combined, "--complex-matrix", "other.npy", "--spectrum", "bins.csv",
            "--phase", "--reassign", "--png", "preview.png", "--floor-db", -8,
            "--max-width", 2, "--max-height", 2)
        self.assertEqual(arrays, self.archive(combined))
        self.assertEqual(arrays["spectrum.npy"], (self.root / "other.npy").read_bytes())

        axes = {"start_sample.npy": starts, "bin.npy": bins,
                "time_s.npy": [(s + m // 2) / RATE for s in starts],
                "frequency_hz.npy": [k * RATE / n for k in bins]}
        for key, values in axes.items():
            raw = self.payload(arrays[key], AXES[key], (len(values),))
            code = {"<u8": "Q", "<u4": "I", "<f8": "d"}[AXES[key]]
            self.assertEqual(struct.unpack(f"<{len(values)}{code}", raw), tuple(values), key)
        meta = arrays["metadata.npy"]
        payload = self.payload(meta, "|u1", (len(meta) - 128,))
        info = json.loads(payload.decode("utf-8"), object_pairs_hook=unique)
        version = subprocess.check_output([BINARY, "--version"], text=True, timeout=10).split()[-1]
        self.assertEqual(info, dict(version=version, sample_rate_hz=RATE, channel=label,
                                    window="periodic_hann", fft=n, window_samples=m, hop=hop,
                                    start_sample=start, end_sample_exclusive=end,
                                    frames=frames, bins=count, first_bin=first, last_bin=last,
                                    normalization="one_sided_peak_amplitude"))
        raw = self.payload(arrays["spectrum.npy"], "<c16", (frames, count))
        roots = [cmath.exp(-1j * math.tau * i / n) for i in range(n)]
        for i, origin in enumerate(starts):
            window = x[origin - start:origin - start + m]
            weighted = [s * math.sin(math.pi * j / m)**2 for j, s in enumerate(window)]
            tolerance = max(map(abs, window)) * 3e-13
            for j, k in enumerate(bins):
                terms = [v * roots[t * k % n] for t, v in enumerate(weighted)]
                dft = complex(math.fsum(t.real for t in terms), math.fsum(t.imag for t in terms))
                expected = dft * ((2 if k in (0, n // 2) else 4) / m)
                measured = complex(*struct.unpack_from("<dd", raw, 16 * (i * count + j)))
                self.assertLessEqual(abs(measured - expected), tolerance, (i, k, measured, expected))
        return archive

    def pcm(self, *channels):
        with wave.open(str(self.source), "wb") as file:
            file.setparams((len(channels), 2, RATE, len(channels[0]), "NONE", "PCM"))
            interleaved = [v for frame in zip(*channels) for v in frame]
            file.writeframes(struct.pack(f"<{len(interleaved)}h", *interleaved))

    def test_cropped_stereo_pair_and_numbered_channel(self):
        rng = random.Random(143)
        a, b = [[rng.randrange(-30000, 30000) for _ in range(184)] for _ in range(2)]
        self.pcm(a, b)
        for label, flags, values in (
            ("side (2,1)", ("--channel", "side", "--pair", "2,1"),
             [(r - l) / 65536 for l, r in zip(a, b)]),
            ("2", ("--channel", 2), [s / 32768 for s in b]),
            ("mix", (), [(l + r) / 65536 for l, r in zip(a, b)]),
        ):
            with self.subTest(channel=label):
                self.verify(values[19:157], start=19, band=(7, 27), flags=flags, label=label)

    def test_singleton_axes_and_center_after_short_clip(self):
        self.pcm([30000] * 23 + [0, 0, 0, -16384, 0, 0, 0] + [31000] * 53)
        self.verify([0, 0, 0, -.5, 0, 0, 0], start=23, m=64, n=128, hop=17, band=(13, 13))

    def test_silent_spectrum_is_compressed(self):
        self.pcm([0] * 459)
        archive = self.verify([0.] * 459, m=64, n=128)
        with zipfile.ZipFile(archive) as z:
            info = z.getinfo("spectrum.npy")
            self.assertEqual(info.compress_type, zipfile.ZIP_DEFLATED)
            self.assertLess(info.compress_size, info.file_size)

    def test_binary64_chirp_full_axes(self):
        x = [.1 + .78 * math.cos(.12 + math.tau * (400.25 * t + 37500 * t**2))
             for t in (i / RATE for i in range(181))]
        fmt = struct.pack("<HHIIHHH", 3, 1, RATE, RATE * 8, 8, 64, 0)
        data = struct.pack(f"<{len(x)}d", *x)
        body = b"WAVE" + chunk(b"fmt ", fmt) + chunk(b"fact", struct.pack("<I", len(x)))
        self.source.write_bytes(chunk(b"RIFF", body + chunk(b"data", data)))
        self.verify(x, m=32, n=128, hop=13, flags=("--allow-float",))

    def test_64_bit_start_axis_from_sparse_rf64(self):
        start = (1 << 32) + 37
        pcm = bytes((75 * i + 41) % 256 for i in range(91))
        total = start + len(pcm)
        fmt = chunk(b"fmt ", struct.pack("<HHIIHH", 1, 1, RATE, RATE, 1, 8))
        body = fmt + b"data\xff\xff\xff\xff"
        ds = struct.pack("<QQQI", 40 + len(body) + total, total, total, 0)
        head = b"RF64\xff\xff\xff\xffWAVE" + chunk(b"ds64", ds) + body
        with self.source.open("w+b", buffering=0) as file:
            # Check sparse allocation before creating a hole beyond 2**32.
            file.seek(1 << 20)
            file.write(b"\0")
            blocks = getattr(os.fstat(file.fileno()), "st_blocks", None)
            if blocks is None or blocks * 512 >= (1 << 18):
                self.skipTest("sparse files unavailable")
            file.seek(0)
            file.write(head)
            try:
                file.seek(len(head) + start)
                file.write(pcm)
            except OSError as error:
                if error.errno in (errno.EFBIG, errno.EOVERFLOW, errno.ENOSPC, errno.EINVAL):
                    self.skipTest("recording exceeds filesystem limits")
                raise
        self.verify([(v - 128) / 128 for v in pcm], start=start, m=16, n=32, hop=7)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
