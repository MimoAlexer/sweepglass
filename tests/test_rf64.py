"""Independent RIFF/RF64 fixtures and sample-accurate CLI acceptance checks."""

import csv
import errno
import json
import math
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
MARK = 0xffffffff
RATE = 8000


def chunk(tag, payload, sentinel=False):
    size = MARK if sentinel else len(payload)
    return struct.pack("<4sI", tag, size) + payload + b"\x00" * (len(payload) % 2)


def pcm_fmt(bits, channels, extensible=False):
    stride = channels * (bits // 8)
    fields = struct.pack("<HHIIHH", 0xfffe if extensible else 1, channels,
                         RATE, RATE * stride, stride, bits)
    if extensible:
        guid = bytes.fromhex("01000000 0000 1000 8000 00aa00389b71")
        fields += struct.pack("<HHI", 22, bits, 0) + guid
    return chunk(b"fmt ", fields)


def riff(body):
    return struct.pack("<4sI4s", b"RIFF", 4 + len(body), b"WAVE") + body


def rf64(body, data_size, samples, table=(), *, trailing_bytes=0, extra=b""):
    entries = b"".join(struct.pack("<4sQ", tag, size) for tag, size in table)
    size = 4 + 8 + 28 + len(entries) + len(extra) + len(body) + trailing_bytes
    fields = struct.pack("<QQQI", size, data_size, samples, len(table))
    head = struct.pack("<4sI4s", b"RF64", MARK, b"WAVE")
    return head + chunk(b"ds64", fields + entries + extra) + body


def replace_number(data, offset, code, value):
    patched = bytearray(data)
    struct.pack_into("<" + code, patched, offset, value)
    return bytes(patched)


def signal_bytes(length):
    return bytes((73 * i + 19 * (i // 17) + 46) % 256 for i in range(length))


class RF64Tests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="sweepglass RF64 ")
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name)
        self.source = self.work / "field recording.wav"

    def invoke(self, *args, code=0):
        cmd = [str(BINARY), self.source.name, *map(str, args)]
        result = subprocess.run(cmd, cwd=self.work, capture_output=True, text=True, timeout=12)
        self.assertEqual(result.returncode, code, f"{cmd!r}\n{result.stderr}")
        self.assertEqual(bool(result.stderr), bool(code), result.stderr)
        if code or "--quiet" in args:
            self.assertEqual(result.stdout, "")
        return result.stdout

    def inspect(self, *args):
        return json.loads(self.invoke("--inspect", *args))

    def compare(self, regular, large, bits, channels, samples, channel="mix"):
        settings = ("--fft", 64, "--hop", 17, "--channel", channel,
                    "--start-s", ".002125", "--end-s", ".025")
        names = ["spectrum", "features", "peaks", "tracks", "pitch", "png", "plot"]
        if channels == 2:
            names.append("stereo")
        reference = None
        for container, recording in (("RF64", large), ("RIFF", regular)):
            self.source.write_bytes(recording)
            plan = self.inspect(*settings)
            self.assertEqual(plan["input"].pop("container"), container)
            self.assertEqual(plan["input"]["samples_per_channel"], samples)
            self.assertEqual(plan["input"]["channels"], channels)
            self.assertEqual(plan["input"]["bits_per_sample"], bits)
            self.assertEqual(plan["input"]["duration_s"], samples / RATE)
            self.assertEqual(plan["selection"]["start_sample"], 17)
            targets = {name: self.work / (container + "." + name) for name in names}
            flags = [item for name, path in targets.items() for item in ("--" + name, path)]
            self.invoke(*settings, "--quiet", "--force", *flags)
            current = {name: path.read_bytes() for name, path in targets.items()}
            self.assertTrue(all(current.values()))
            self.assertEqual(len(current["features"].splitlines()), plan["stft"]["frames"] + 1)
            if reference is not None:
                self.assertEqual(plan, reference[0])
                for name in names:
                    self.assertEqual(current[name], reference[1][name], name)
            reference = plan, current

    def reject(self, invalid):
        marker = self.work / "keep.csv"
        marker.write_bytes(b"keep this export")
        expected = set(self.work.iterdir()) | {self.source}
        for name, recording in invalid.items():
            with self.subTest(reason=name):
                self.source.write_bytes(recording)
                self.invoke("--inspect", code=1)
                self.invoke("--force", "--features", marker, "--end-s", ".001", code=1)
                self.assertEqual(marker.read_bytes(), b"keep this export")
                self.assertEqual(set(self.work.iterdir()), expected)

    def test_equivalent_pcm_and_extensible_recordings(self):
        for bits, channels, extended, channel in ((8, 1, False, "mix"), (16, 2, False, "side"),
                                                   (24, 3, True, "3"), (32, 2, True, "mid")):
            with self.subTest(bits=bits, channels=channels):
                n = 257
                pcm = signal_bytes(n * channels * (bits // 8))
                fmt = pcm_fmt(bits, channels, extended)
                # Unknown sample count is allowed. Recover it from byte count and stride.
                count = 0 if bits in (8, 32) else n
                large = rf64(fmt + chunk(b"data", pcm, True), len(pcm), count)
                self.compare(riff(fmt + chunk(b"data", pcm)), large, bits, channels, n, channel)

    def test_match_table_by_id_and_occurrence_skip_regular_chunks_and_odd_pads(self):
        pcm = signal_bytes(255)
        fmt = pcm_fmt(8, 1)
        # Table order differs across IDs. Only sentinel occurrences consume entries.
        table = [(b"INFO", 6), (b"JUNK", 3), (b"JUNK", 8)]
        body = (chunk(b"JUNK", b"abc", True) + fmt + chunk(b"JUNK", b"xy")
                + chunk(b"INFO", b"123456", True) + chunk(b"data", pcm, True)
                + chunk(b"JUNK", b"abcdefgh", True))
        self.compare(riff(fmt + chunk(b"data", pcm)), rf64(body, 255, 255, table), 8, 1, 255)

    def test_counted_final_zero_pad_has_narrow_exception(self):
        # With a three-byte stride, a 256-byte data chunk is invalid unless the
        # final byte can be proved to be a counted pad after 85 complete frames.
        fmt = pcm_fmt(24, 1)
        pcm = signal_bytes(255)
        padded = fmt + chunk(b"data", pcm + b"\0", True)
        self.compare(riff(fmt + chunk(b"data", pcm)), rf64(padded, 256, 85), 24, 1, 85)
        self.reject({
            "unspecified count": rf64(padded, 256, 0),
            "wrong count": rf64(padded, 256, 84),
            "nonzero pad": rf64(padded[:-1] + b"\x01", 256, 85),
            "not final": rf64(padded + chunk(b"JUNK", b"x"), 256, 85),
            "even audio size": rf64(fmt + chunk(b"data", pcm[:252] + b"\0", True), 253, 84),
            "two extra bytes": rf64(fmt + chunk(b"data", pcm + b"\0\0", True), 257, 85),
        })

    def test_exact_sample_ranges_and_exclusivity(self):
        pcm = signal_bytes(257)
        fmt = pcm_fmt(8, 1)
        for tag, recording in (("RIFF", riff(fmt + chunk(b"data", pcm))),
                               ("RF64", rf64(fmt + chunk(b"data", pcm, True), 257, 257))):
            with self.subTest(container=tag):
                self.source.write_bytes(recording)
                for bounds, seconds in (
                    (("--start-sample", 17, "--end-sample", 200), ("--start-s", ".002125", "--end-s", ".025")),
                    (("--start-sample", 256), ("--start-s", ".032")),
                    (("--end-sample", 1), ("--end-s", ".000125")),
                ):
                    self.assertEqual(self.inspect(*bounds), self.inspect(*seconds))
                for flags in (("--start-sample", 0, "--end-s", ".01"),
                              ("--end-sample", 30, "--start-s", "0"),
                              ("--start-sample", 1, "--start-s", ".001"),
                              ("--end-sample", 1, "--end-s", ".001"),
                              ("--start-sample", 4, "--end-sample", 4),
                              ("--start-sample", 257), ("--end-sample", 0),
                              ("--start-sample", "-1"), ("--end-sample", "1.5"),
                              ("--start-sample", 1 << 64), ("--end-sample", 1 << 64)):
                    with self.subTest(options=flags):
                        self.invoke("--inspect", *flags, code=2)

    def test_structure_sizes_counts_and_truncation(self):
        fmt = pcm_fmt(16, 2)
        pcm = signal_bytes(192)
        audio = chunk(b"data", pcm, True)
        body = fmt + audio
        base = rf64(body, len(pcm), 48)
        junk = chunk(b"JUNK", b"skip")
        ds = base[12:48]
        displaced = rf64(junk + body, len(pcm), 48)
        self.reject({
            "main size not sentinel": replace_number(base, 4, "I", len(base) - 8),
            "data size not sentinel": replace_number(base, 48 + len(fmt) + 4, "I", len(pcm)),
            "missing ds64": base[:12] + body,
            "ds64 not leading": displaced[:12] + junk + displaced[12:48] + body,
            "duplicate ds64": rf64(ds + body, len(pcm), 48),
            "ds64 in RIFF": riff(ds + fmt + chunk(b"data", pcm)),
            "short ds64": replace_number(base, 16, "I", 26),
            "sentinel ds64": replace_number(base, 16, "I", MARK),
            "extra ds64 bytes": rf64(body, len(pcm), 48, extra=b"\0\0"),
            "missing table bytes": replace_number(base, 44, "I", 1),
            "riff size off by one": replace_number(base, 20, "Q", len(base) - 7),
            "riff size wrong high word": replace_number(base, 20, "Q", (1 << 32) + len(base) - 8),
            "riff size overflow": replace_number(base, 20, "Q", (1 << 64) - 1),
            "truncated ds64": base[:43],
            "truncated audio": rf64(body[:-4], len(pcm), 48),
            "extra partial chunk": rf64(body + b"abc", len(pcm), 48),
            "short data declaration": rf64(body, len(pcm) - 4, 47),
            "data size wrong high word": rf64(body, (1 << 32) + len(pcm), 0),
            "empty data": rf64(fmt + chunk(b"data", b"", True), 0, 0),
            "incomplete sample frame": rf64(fmt + chunk(b"data", pcm[:-2], True), 190, 0),
            "interleaved count": rf64(body, len(pcm), 96),
            "sample count wrong high word": rf64(body, len(pcm), (1 << 32) + 48),
            "duplicate data": rf64(body + audio, len(pcm), 48),
            "missing data": rf64(fmt, len(pcm), 48),
            "missing fmt": rf64(audio, len(pcm), 48),
        })

    def test_missing_unused_and_inconsistent_table_entries(self):
        body = pcm_fmt(8, 1) + chunk(b"data", bytes(range(64)), True)
        first = chunk(b"JUNK", b"abc", True)
        second = chunk(b"JUNK", b"abcdefgh", True)
        entry = (b"JUNK", 3)
        self.reject({
            "unlisted sentinel": rf64(first + body, 64, 64),
            "second occurrence missing": rf64(first + body + second, 64, 64, [entry]),
            "wrong id": rf64(first + body, 64, 64, [(b"INFO", 3)]),
            "wrong occurrence order": rf64(first + second + body, 64, 64, [(b"JUNK", 8), entry]),
            "unused entry": rf64(body, 64, 64, [entry]),
            "unused duplicate": rf64(first + body, 64, 64, [entry, entry]),
            "ordinary size consumes no entry": rf64(chunk(b"JUNK", b"abc") + body, 64, 64, [entry]),
            "redundant data entry": rf64(body, 64, 64, [(b"data", 64)]),
            "missing odd pad": rf64(body + first[:-1], 64, 64, [entry]),
            "chunk exceeds bounds": rf64(body + first, 64, 64, [(b"JUNK", (1 << 64) - 1)]),
        })

    def test_sparse_recording_beyond_four_gib_seek_and_decode(self):
        # One PCM8 frame per byte. Only the header, 128 final samples and an
        # ancillary chunk beyond 4 GiB are ever written or exported.
        start = (1 << 32) + 64
        total = start + 128
        tone = bytes([192, 128, 64, 128]) * 16 + bytes([160, 128, 96, 128]) * 16
        footer = chunk(b"TAIL", b"sidecar", True)
        body = pcm_fmt(8, 1) + struct.pack("<4sI", b"data", MARK)
        head = rf64(body, total, total, [(b"TAIL", 7)], trailing_bytes=total + len(footer))
        with self.source.open("w+b", buffering=0) as stream:
            # Probe for holes on this exact filesystem before seeking far.
            stream.seek(1 << 20)
            stream.write(b"\0")
            blocks = getattr(os.fstat(stream.fileno()), "st_blocks", None)
            if blocks is None or blocks * 512 >= (1 << 18):
                self.skipTest("sparse files unavailable")
            stream.seek(0)
            stream.truncate(0)
            stream.write(head)
            try:
                stream.seek(len(head) + start)
                stream.write(tone + footer)
            except OSError as error:
                if error.errno in (errno.EFBIG, errno.EOVERFLOW, errno.ENOSPC, errno.EINVAL):
                    self.skipTest("filesystem cannot represent the sparse recording")
                raise
            stat = os.fstat(stream.fileno())
            self.assertEqual(stat.st_size, len(head) + total + len(footer))
            self.assertLess(stat.st_blocks * 512, 1 << 20)

        plan = self.inspect("--fft", 64, "--hop", 1, "--top", 32769)
        self.assertEqual(plan["input"]["container"], "RF64")
        self.assertEqual(plan["input"]["samples_per_channel"], total)
        self.assertEqual(plan["stft"]["frames"], total - 63)
        self.assertEqual(plan["csv"]["spectrum_rows"], (total - 63) * 33)
        self.assertEqual(plan["csv"]["peak_rows_upper_bound"], (total - 63) * 17)
        self.assertFalse(plan["image"]["fits_limits"])

        settings = ("--fft", 64, "--hop", 64, "--top", 1)
        bounds = ("--start-sample", start, "--end-sample", total)
        tail = self.inspect(*settings, *bounds)
        self.assertEqual(tail["selection"]["start_sample"], start)
        self.assertEqual(tail["selection"]["end_sample_exclusive"], total)
        self.assertEqual(tail["stft"]["frames"], 2)
        self.assertEqual(tail, self.inspect(*settings, "--start-s", "536870.920", "--end-s", "536870.936"))
        self.invoke(*settings, *bounds, "--quiet", "--peaks", "peaks.csv", "--features", "levels.csv")
        with (self.work / "peaks.csv").open(newline="", encoding="ascii") as stream:
            peaks = list(csv.DictReader(stream))
        with (self.work / "levels.csv").open(newline="", encoding="ascii") as stream:
            levels = list(csv.DictReader(stream))
        self.assertEqual((len(peaks), len(levels)), (2, 2))
        for i, amplitude in enumerate((.5, .25)):
            for row in (levels[i], peaks[i]):
                self.assertEqual(int(row["start_sample"]), start + i * 64)
                self.assertAlmostEqual(float(row["time_s"]), (start + i * 64 + 32) / RATE)
            self.assertEqual(int(peaks[i]["bin"]), 16)
            self.assertAlmostEqual(float(peaks[i]["amplitude"]), amplitude, places=11)
            self.assertAlmostEqual(float(levels[i]["rms"]), amplitude / math.sqrt(2), places=11)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
