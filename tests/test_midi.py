"""Read Sweepglass SMF bytes independently and compare timing to --notes intervals."""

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
MAX_DELTA = (1 << 28) - 1


def melody(keys, m=512, hop=512, rate=8192, reference=440):
    """One item per frame, with zeros where adjacent frames overlap."""
    overlap = m - hop
    samples = []
    for i, key in enumerate(keys):
        hz = reference * 2 ** ((key - 69) / 12) if key is not None else 0
        samples += [0] * overlap
        samples += [round(18000 * math.sin(math.tau * hz * j / rate + 0.37 * i))
                    if hz else 0 for j in range(m - 2 * overlap)]
    return samples + [0] * overlap


def expected_events(notes, start, end, rate, bpm):
    tempo = (60_000_000 + bpm // 2) // bpm

    def tick(position):
        whole, remainder = divmod((int(position) - start) * 960_000_000, rate * tempo)
        return whole + int(remainder * 2 >= rate * tempo)

    # Store absolute ticks and event bytes, excluding the metadata length.
    events = [(0, b"\xff\x51" + tempo.to_bytes(3, "big"))]
    for row in notes:
        key = int(row["semitone"])
        on = tick(row["start_sample"])
        off = tick(row["end_sample_exclusive"])
        if 0 <= key <= 127 and off > on:
            events.extend([(on, bytes([0x90, key, 96])), (off, bytes([0x80, key, 0]))])
    events.append((tick(end), b"\xff\x2f"))
    last = 0
    for when, message in events:
        while when - last > MAX_DELTA:
            last += MAX_DELTA
            yield last, b"\xff\x01"
        yield when, message
        last = when


class MidiTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="sweepglass midi ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.wav = self.root / "melody.wav"
        self.notes = self.root / "notes.csv"
        self.midi = self.root / "notes.mid"

    def decode(self, data):
        """Type 0, explicit statuses and canonical variable-length quantities."""
        stream = io.BytesIO(data)

        def read(n):
            chunk = stream.read(n)
            self.assertEqual(len(chunk), n, "truncated MIDI field")
            return chunk

        def vlq():
            value = 0
            for size in range(1, 5):
                b = read(1)[0]
                value = 128 * value + (b & 127)
                if b < 128:
                    self.assertEqual(size, max(1, (value.bit_length() + 6) // 7),
                                     "non-minimal MIDI quantity")
                    return value
            self.fail("MIDI quantity exceeds four bytes")

        self.assertEqual(struct.unpack(">4sIHHH4sI", read(22)),
                         (b"MThd", 6, 0, 1, 960, b"MTrk", len(data) - 22))
        when = 0
        events = []
        while stream.tell() < len(data):
            when += vlq()
            status = read(1)
            if status == b"\xff":
                kind = read(1)
                message = status + kind + read(vlq())
            else:
                self.assertIn(status, (b"\x80", b"\x90"))
                message = status + read(2)
            events.append((when, message))
        return events

    def check(self, samples, *, rate=8192, m=512, hop=512, start=0, end=None,
              bpm=None, options=()):
        end = len(samples) if end is None else end
        with wave.open(str(self.wav), "wb") as file:
            file.setparams((1, 2, rate, len(samples), "NONE", "not compressed"))
            file.writeframes(struct.pack(f"<{len(samples)}h", *samples))

        def run(*outputs):
            args = [BINARY, self.wav, "--quiet", "--force", "--window", m, "--fft", 2 * m,
                    "--hop", hop, "--start-sample", start, "--end-sample", end,
                    *options, *outputs]
            result = subprocess.run(list(map(str, args)), cwd=self.root, timeout=20,
                                    capture_output=True)
            self.assertEqual(result.returncode, 0, f"{result.args!r}\n{result.stderr!r}")

        run("--notes", self.notes)
        standalone = self.notes.read_bytes()
        with self.notes.open(encoding="ascii", newline="") as file:
            rows = list(csv.DictReader(file))
        expected = list(expected_events(rows, start, end, rate, 120 if bpm is None else bpm))
        midi_options = ["--midi", self.midi]
        if bpm is not None:
            midi_options += ["--midi-bpm", bpm]
        run(*midi_options)
        data = self.midi.read_bytes()
        events = self.decode(data)
        self.assertEqual(events, expected)
        run(*midi_options, "--notes", self.notes, "--pitch", "pitch.csv",
            "--note-labels", "labels.txt")
        self.assertEqual(self.notes.read_bytes(), standalone)
        self.assertEqual(self.midi.read_bytes(), data)
        return rows, events

    def test_absolute_crops_half_tick_and_adjacent_notes(self):
        body = melody([57, 57, 57, 61, 61, None, 69, 69], hop=499)
        samples = [32767] * 19 + body + [-32768] * 148
        _, events = self.check(samples, hop=499, start=19, end=19 + len(body) + 77)
        # The first shared boundary at sample 1504 from the crop is 352.5 ticks.
        self.assertEqual(events[1:4], [(0, b"\x90\x39\x60"), (353, b"\x80\x39\x00"),
                                      (353, b"\x90\x3d\x60")])
        self.assertGreater(events[-1][0], events[-2][0])

    def test_tempo_gap_filter_and_odd_rate(self):
        keys = [57, 57, None, 57, 57, 61, 57, 57, None, 57, 69, 69, 69]
        body = melody(keys, hop=499, rate=11003)
        samples = [0] * 73 + body + [0] * 311
        for bpm in (20, 137, 299, 300):
            with self.subTest(bpm=bpm):
                rows, _ = self.check(samples, rate=11003, hop=499, bpm=bpm,
                                     start=73, end=73 + len(body) + 119,
                                     options=("--note-gap", 1, "--note-min", 3,
                                              "--pitch-low", 100, "--pitch-high", 600))
                self.assertEqual([r["note"] for r in rows], ["A3", "A3", "A4"])

    def test_out_of_range_keys_omitted_without_clamping(self):
        body = melody([57, 57, 69, 69, 76, 76, 57, 57])
        for key, retained in [(0, [0, 7]), (127, [115, 127, 115]), (175, [])]:
            with self.subTest(key=key):
                tuning = 440 * 2 ** ((69 - key) / 12)
                rows, events = self.check(body, options=("--a4-hz", tuning))
                self.assertEqual(len(rows), 4)
                self.assertEqual([msg[1] for _, msg in events if msg[0] == 0x90], retained)

    def test_skip_notes_collapsing_to_zero_ticks(self):
        keys = [69, 69, None, None, 69, 69, None, None, 69, 69, 69]
        body = melody(keys, 64, 64, 192000, 12000)
        rows, events = self.check(body, rate=192000, m=64, hop=64, bpm=20,
                                  options=("--a4-hz", 12000))
        self.assertEqual(len(rows), 3)
        self.assertEqual(events[1:-1], [(0, b"\x90\x45\x60"), (1, b"\x80\x45\x00")])

    def test_silent_and_short_clips_still_have_tempo_and_end(self):
        for samples in ([0] * 4223, melody([69])[:127], [0]):
            with self.subTest(samples=len(samples)):
                rows, events = self.check(samples, options=("--note-min", 1))
                self.assertEqual(rows, [])
                self.assertEqual(len(events), 2)

    def test_exact_maximum_delta_needs_no_continuation(self):
        _, silent = self.check([0] * 816591, rate=11, m=1024, hop=1024, bpm=226)
        self.assertEqual(silent[1:], [(MAX_DELTA, b"\xff\x2f")])

    def test_large_delta_continuations_between_notes_and_at_end(self):
        # At one sample per second these tiny files span many hours in MIDI time.
        body = melody([69, 69] + [None] * 450 + [69, 69], 256, 256, 1, 0.15625)
        rows, events = self.check(body, rate=1, m=256, hop=256, bpm=299,
                                  options=("--a4-hz", 0.15625))
        self.assertEqual(len(rows), 2)
        self.assertEqual([msg for _, msg in events[3:5]], [b"\xff\x01"] * 2)
        _, silent = self.check([0] * 55925, rate=1, m=256, hop=256, bpm=300)
        self.assertEqual(silent[1:], [(MAX_DELTA, b"\xff\x01"), (268440000, b"\xff\x2f")])


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
