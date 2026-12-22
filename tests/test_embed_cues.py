"""Independent detection positions, PCM codes and re-import for --embed-cues."""

import csv
import json
import math
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
RATE = 8192
START = 37
ALL = ("audio", "band-audio", "aligned-audio")


def chunk(name, body):
    return name + struct.pack("<I", len(body)) + body + bytes(len(body) % 2)


def wav(channels, bits, pcm, markers):
    stride = channels * bits // 8
    fmt = struct.pack("<HHIIHH", 1, channels, RATE, RATE * stride, stride, bits)
    body = b"WAVE" + chunk(b"fmt ", fmt) + chunk(b"data", pcm)
    if markers:
        points = b"".join(struct.pack("<II4sIII", key, t, b"data", 0, 0, t)
                          for key, t in markers)
        body += chunk(b"cue ", struct.pack("<I", len(markers)) + points)
    return chunk(b"RIFF", body)


def read_rows(path):
    with path.open("r", encoding="ascii", newline="") as file:
        return list(csv.DictReader(file))


def impulses(levels):
    # Half-overlap puts each impulse at a frame center and at the neighboring
    # window's zero-valued endpoint. Each burst affects exactly one spectrum.
    return [0] * 16 + [v for level in levels for v in [level] + [0] * 15]


def notes():
    # At M=512, H=509, the three samples shared by adjacent frames are zero.
    result = []
    keys = [57, 57, None, 57, 61, 61, 61, 62, 69, 69, None, 69]
    for i, key in enumerate(keys):
        hz = 432 * 2 ** ((key - 69) / 12) if key is not None else 0
        result += [0] * 3
        result += [round(18000 * math.sin(math.tau * hz * j / RATE + i * .37))
                   if hz else 0 for j in range(506)]
    return result + [0] * 3 + [32000] * 47


class EmbeddedCueTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="sweepglass embed ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def run_cli(self, source, *args):
        proc = subprocess.run(list(map(str, (BINARY, source, *args))), cwd=self.root,
                              capture_output=True, timeout=20)
        self.assertEqual(proc.returncode, 0, f"{proc.args!r}\n{proc.stderr!r}")
        return proc.stdout

    def check(self, detector, signal, m, hop, positions, *, lag=0, controls=(), kinds=ALL):
        source = self.root / "stereo.wav"
        right = [30000] * START + signal + [-30000] * m
        left = [(i * 25391 % 65536) - 32768 for i in range(len(right))]
        raw = b"".join(struct.pack("<hh", l, r) for l, r in zip(left, right))
        # A pre-existing cue inside the region must not leak into generated cues.
        source.write_bytes(wav(2, 16, raw, [(900, START + 1)]))
        end = START + len(signal)
        settings = ("--start-sample", START, "--end-sample", end, "--channel", 2,
                    "--window", m, "--fft", 2 * m, "--hop", hop)
        table = self.root / "standalone.csv"
        csv_flag = "--" + detector
        flags = ("--force", "--quiet", *settings)
        self.run_cli(source, *flags, csv_flag, table, *controls)
        rows = read_rows(table)
        if detector == "onsets":
            actual = [(i, int(row["start_sample"]) + m // 2)
                      for i, row in enumerate(rows, 1)]
        else:
            field = "event_id" if detector == "events" else "note_id"
            actual = [(int(row[field]), int(row["start_sample"])) for row in rows]
        points = [(i, START + t) for i, t in enumerate(positions, 1)]
        self.assertEqual(actual, points)

        embed = ("--embed-cues", detector, *controls)
        alignment = ("--lag-samples", lag) if "aligned-audio" in kinds else ()
        plan = json.loads(self.run_cli(source, "--inspect", *settings, *embed, *alignment))
        self.assertEqual(plan["selection"]["start_sample"], START)
        self.assertEqual(plan["selection"]["end_sample_exclusive"], end)

        def render(prefix, *options):
            files = {kind: self.root / (prefix + kind + ".wav") for kind in kinds}
            targets = [x for kind in kinds for x in ("--" + kind, files[kind])]
            self.run_cli(source, *flags, *alignment, *targets, *options)
            return files

        plain = render("plain-")
        generated = render("embed-", *embed)
        combined_csv = self.root / "combined.csv"
        combined = render("both-", csv_flag, combined_csv, *embed)
        self.assertEqual(combined_csv.read_bytes(), table.read_bytes())

        for kind in kinds:
            if kind == "aligned-audio":
                first, stop = START + max(0, -lag), end - max(0, lag)
                channels = 2
                pcm = b"".join(struct.pack("<ii", left[t] << 16, right[t + lag] << 16)
                               for t in range(first, stop))
            else:
                first, stop = START, end
                channels = 1
                pcm = b"".join(struct.pack("<i", sample << 16) for sample in signal)
            expected = [(i, t - first) for i, t in points if first <= t <= stop]
            original = plain[kind].read_bytes()
            self.assertEqual(original, wav(channels, 32, pcm, []), kind)
            actual = generated[kind].read_bytes()
            self.assertEqual(actual, wav(channels, 32, pcm, expected), kind)
            self.assertEqual(combined[kind].read_bytes(), actual, kind)
            if not expected:
                self.assertEqual(actual, original)
            markers = self.root / (kind + ".csv")
            self.run_cli(generated[kind], "--force", "--quiet", "--cues", markers)
            self.assertEqual([(int(r["cue_id"]), int(r["sample"]), int(r["position"]))
                              for r in read_rows(markers)], [(i, t, t) for i, t in expected])

    def test_onsets_centers_and_pending_last_frame(self):
        levels = [0, 16000, 0, 0, 0, 8000, 0, 0, 0, 12000, 0, 0, 20000]
        x = impulses(levels) + [32767] * 7
        # The stronger last hit suppresses the one at 160, exactly three frames away.
        # Centers 96 and 208 fall exactly at a cropped start and exclusive end.
        for lag in (-96, 23, 24):
            with self.subTest(lag=lag):
                self.check("onsets", x, 32, 16, [32, 96, 208], lag=lag,
                           controls=("--onset-radius", 3, "--onset-db", -24))

    def test_event_impulses_odd_hop_and_final_interval(self):
        # Frame-center impulses clear the threshold only in their own windows.
        # A single gap is bridged, and the isolated hit in frame 9 is discarded.
        x = [0] * (32 + 14 * 13 + 6)
        for frame in (0, 2, 5, 6, 9, 13, 14):
            x[16 + frame * 13] = 30000
        for lag in (-75, 41):
            with self.subTest(lag=lag):
                self.check("events", x, 32, 13, [0, 75, 179], lag=lag,
                           controls=("--event-gap", 1, "--event-min", 2, "--event-db", -18))

    def test_filtered_notes_gap_and_final_held_note(self):
        # Frame 7 is a filtered semitone. The final note is accepted only at EOF.
        for lag in (-2038, 2084):
            with self.subTest(lag=lag):
                self.check("notes", notes(), 512, 509, [0, 2038, 4074], lag=lag,
                           kinds=("audio", "aligned-audio"),
                           controls=("--note-gap", 1, "--note-min", 3, "--a4-hz", 432))
        held = [round(17000 * math.sin(math.tau * 440 * t / RATE)) for t in range(1024)]
        self.check("notes", held, 512, 256, [0], kinds=("band-audio",))

    def test_single_wave_writer_without_detector_table(self):
        for kind in ALL:
            with self.subTest(kind=kind):
                self.check("onsets", impulses([0, 16000, 0, 22000]), 32, 16, [64],
                           kinds=(kind,))

    def test_quiet_and_no_markers_left_after_alignment(self):
        for detector in ("onsets", "notes", "events"):
            with self.subTest(detector=detector):
                self.check(detector, [0] * 777, 256, 61, [], lag=-37)
        self.check("onsets", impulses([0, 18000, 0, 0]), 32, 16, [32], lag=-33)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
