"""External WAV noise references through the native Sweepglass CLI."""

import json
import math
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
import wave


BINARY = Path(__file__).resolve().parents[1] / "sweepglass"
GRID = ("--fft", 512, "--window", 256, "--hop", 95, "--min-hz", 256, "--max-hz", 1024)
CROP = ("--start-sample", 256, "--end-sample", 1191)
RANGE = ("--noise-range", "1739:2352")
PROFILE = ("--noise-profile", "learn.csv")
FILTER = ("--band-audio", "filtered.wav")


def reference(channels=3, count=2457, rate=8192, bad=None):
    # Small RF64 with 20 valid bits in 24-bit containers. Speakers are
    # FC, SL and SR in ascending mask order, with one tone per channel.
    stride = 3 * channels
    mask = {1: 0x4, 2: 0x204, 3: 0x604}[channels]
    fmt = struct.pack("<HHIIHHHHI", 0xfffe, channels, rate, rate * stride, stride, 24, 22, 20, mask)
    fmt += bytes.fromhex("01000000 0000 1000 8000 00aa00389b71")
    data = bytearray()
    for i in range(count):
        for hz in (512, 768, 960)[:channels]:
            value = round(120000 * math.sin(math.tau * hz * i / rate))
            data.extend(((value << 4) | int(i == bad)).to_bytes(3, "little", signed=True))
    chunks = b"fmt " + struct.pack("<I", len(fmt)) + fmt + b"data" + bytes([255]) * 4
    chunks += data + bytes(len(data) % 2)
    ds64 = struct.pack("<4sIQQQI", b"ds64", 28, 40 + len(chunks), len(data), count, 0)
    return b"RF64" + bytes([255]) * 4 + b"WAVE" + ds64 + chunks


class NoiseFileCliTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="private_room_B51 ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "capture_V47.wav"
        self.room = self.root / "noise room_A92.wav"
        self.room.write_bytes(reference())
        self.external = ("--noise-file", self.room)
        with wave.open(str(self.source), "wb") as out:
            out.setparams((2, 2, 8192, 0, "NONE", "not compressed"))
            data = bytearray()
            for i in range(1600):
                t = math.tau * i / 8192
                data.extend(struct.pack("<hh", round(6000 * math.sin(512 * t)),
                                        round(3900 * math.cos(768 * t))))
            out.writeframes(data)

    def snapshot(self):
        state = {}
        for path in self.root.iterdir():
            stat = path.lstat()
            data = os.readlink(path) if path.is_symlink() else path.read_bytes()
            state[path.name] = stat.st_ino, stat.st_size, stat.st_mtime_ns, data
        return state

    def invoke(self, *args, code=0, source=None):
        before = self.snapshot() if code or "--inspect" in args else None
        cmd = [BINARY, source or self.source, *args]
        p = subprocess.run(list(map(str, cmd)), cwd=self.root, capture_output=True,
                           text=True, timeout=20)
        self.assertEqual(p.returncode, code, f"{cmd!r}\n{p.stderr}")
        if before is not None:
            self.assertEqual(self.snapshot(), before)
        if code or "--quiet" in args:
            self.assertEqual(p.stdout, "")
        if code:
            self.assertIn("sweepglass:", p.stderr)
            self.assertNotIn(".sweepglass-", p.stderr)
            return p.stderr
        self.assertEqual(p.stderr, "")
        return p.stdout

    def export(self, names, *args, source=None):
        with tempfile.TemporaryDirectory(dir=self.root) as folder:
            paths = {name: Path(folder) / name for name in names}
            flags = [item for name, path in paths.items() for item in ("--" + name, path)]
            self.invoke(*args, *flags, "--quiet", source=source)
            self.assertEqual(set(Path(folder).iterdir()), set(paths.values()))
            return {name: path.read_bytes() for name, path in paths.items()}

    def test_external_plan_has_its_own_route_geometry_and_no_file_names(self):
        options = (*GRID, *CROP, "--channel", "side", "--pair", "2,1", "--inspect")
        plain = json.loads(self.invoke(*options))
        self.assertNotIn("noise_reference", plain)
        local = json.loads(self.invoke(*options, "--noise-range", "0:256"))
        self.assertEqual(set(local["noise_reference"]), {
            "start_sample", "end_sample_exclusive", "frames", "ignored_tail_samples",
            "noise_factor", "reduction_db",
        })
        for extras, channel, start, end, frames, tail, factor, db in (
            ((), "mix", 0, 2457, 24, 16, 1, 18),
            ((*RANGE, "--noise-channel", "sR"), "SR", 1739, 2352, 4, 72, 1, 18),
            (("--noise-channel", 3, "--noise-factor", .5, "--reduction-db", 7.5),
             "3", 0, 2457, 24, 16, .5, 7.5),
        ):
            text = self.invoke(*options, *self.external, *extras)
            for path in (self.source, self.room, self.root):
                self.assertNotIn(path.name, text)
            plan = json.loads(text)
            self.assertEqual(plan.pop("noise_reference"), {
                "source": "external", "container": "RF64", "sample_rate_hz": 8192,
                "channels": 3, "bits_per_sample": 24, "valid_bits_per_sample": 20,
                "samples_per_channel": 2457, "channel": channel,
                "start_sample": start, "end_sample_exclusive": end, "frames": frames,
                "ignored_tail_samples": tail, "noise_factor": factor, "reduction_db": db,
            })
            self.assertEqual(plan["csv"].pop("noise_profile_rows"), 49)
            self.assertEqual(plan, plain)

    def test_external_profiles_match_direct_learning_and_ignore_target_routing(self):
        profiles = ("noise-profile",)
        for channels, labels in ((3, ("mix", "FC", "sl", "3")), (2, ("mix", "mid", "side"))):
            self.room.write_bytes(reference(channels))
            results = {}
            for label in labels:
                with self.subTest(channels=channels, noise=label):
                    route = ("--noise-channel", label)
                    external = self.export(profiles, *GRID, *CROP, *RANGE, *self.external,
                                           "--pair", "2,1", "--channel", "side", *route)
                    local = self.export(profiles, *GRID, *RANGE, "--channel", label, source=self.room)
                    self.assertEqual(external, local)
                    results[label] = external["noise-profile"]
            self.assertEqual(len(set(results.values())), 4 if channels == 3 else 2)
            default = self.export(profiles, *GRID, *RANGE, *self.external, "--channel", 1)
            self.assertEqual(default["noise-profile"], results["mix"])

    def test_full_reference_only_changes_filtered_audio(self):
        options = (*GRID, *CROP, "--channel", 1)
        names = ("audio", "channel-stats", "aligned-audio", "stereo", "features", "spectrum",
                 "envelope", "waveform", "plot", "png", "band-audio")
        base = self.export(names, *options)
        ext = (*options, *self.external, "--noise-channel", "FC")
        reduced = self.export((*names, "noise-profile"), *ext)
        for key in names:
            if key != "band-audio":
                self.assertEqual(reduced[key], base[key], key)
        self.assertNotEqual(reduced["band-audio"], base["band-audio"])
        standalone = self.export(("band-audio",), *options, *self.external, "--noise-channel", 1,
                                 "--noise-range", "0:2457", "--noise-factor", 1, "--reduction-db", 18)
        self.assertEqual(standalone["band-audio"], reduced["band-audio"])
        disabled = self.export(("band-audio",), *ext, "--noise-factor", 0)
        self.assertEqual(disabled["band-audio"], base["band-audio"])
        full = self.export(("noise-profile",), *GRID, "--noise-range", "0:2457",
                           "--channel", 1, source=self.room)
        self.assertEqual(reduced["noise-profile"], full["noise-profile"])

    def test_mono_pcm8_and_asymmetric_target_and_reference_ranges(self):
        with wave.open(str(self.room), "wb") as out:
            out.setparams((1, 1, 8192, 0, "NONE", "not compressed"))
            out.writeframes(bytes((128, 192, 128, 64)) * 64)
        opts = (*GRID, *CROP, *self.external, "--channel", "side")
        plan = json.loads(self.invoke(*opts, "--inspect"))
        ref = plan["noise_reference"]
        self.assertEqual((ref["container"], ref["channels"], ref["bits_per_sample"], ref["frames"]),
                         ("RIFF", 1, 8, 1))
        self.export(("noise-profile", "band-audio"), *opts, "--noise-channel", 1)
        for extra in (("--noise-range", "0:257"), ("--noise-channel", 2), ("--noise-channel", "FC"),
                      ("--noise-channel", "side"), ("--noise-channel", "mid")):
            self.invoke(*opts, *extra, "--inspect", code=2)

    def test_usage_failures_are_read_only(self):
        help_text = subprocess.check_output([BINARY, "--help"], text=True, timeout=10)
        for flag in ("--noise-file", "--noise-channel"):
            self.assertIn(flag, help_text)
        existing = self.root / PROFILE[1]
        existing.write_bytes(b"old profile")
        for options in (
            self.external, (*self.external, "--audio", "ordinary.wav"), (*FILTER, "--noise-file"),
            (*PROFILE, "--noise-file", ""), (*self.external, *self.external, *FILTER),
            (*PROFILE, "--noise-channel", "mix", "--noise-range", "0:256"),
            ("--inspect", "--noise-channel", 1), (*self.external, *FILTER, "--noise-channel"),
            (*self.external, *PROFILE, "--noise-channel", 1, "--noise-channel", 2),
            (*self.external, *PROFILE, "--noise-factor", 1),
            (*self.external, *PROFILE, "--reduction-db", 18),
        ):
            with self.subTest(options=options):
                self.invoke(*GRID, *options, code=2)
        for value in ("mid", "side", 4, 0, -1, "1.5", "FL", "SL,SR", "unlisted", ""):
            with self.subTest(channel=value):
                self.invoke(*GRID, *self.external, *PROFILE, "--force", "--noise-channel", value, code=2)
        for start_end in ("0:255", "2202:2457", "2202:2458", "0:2458"):
            self.invoke(*GRID, *self.external, "--noise-range", start_end, "--inspect", code=2)
        for invalid in (reference(rate=8000), reference(count=255)):
            self.room.write_bytes(invalid)
            self.invoke(*GRID, *self.external, "--inspect", code=2)
            self.invoke(*GRID, *self.external, *PROFILE, *FILTER, "--force", code=2)

    def test_bad_reference_cannot_replace_existing_outputs(self):
        prior = self.root / PROFILE[1]
        prior.write_bytes(b"old measurements")
        exports = (*GRID, *PROFILE, *FILTER, "--force", "--quiet")
        self.invoke(*exports, "--noise-file", "missing.wav", code=1)
        for data in (b"not a WAV", reference()[:-2]):
            self.room.write_bytes(data)
            self.invoke(*GRID, *self.external, "--inspect", code=1)
            self.invoke(*exports, *self.external, code=1)
        # Inspect sees only metadata. Learning must actually decode the
        # reference, including the part after the target's end.
        self.room.write_bytes(reference(bad=1901))
        self.invoke(*GRID, *self.external, *RANGE, "--inspect")
        for mode in ((), RANGE):
            error = self.invoke(*exports, *self.external, *mode, code=1)
            self.assertIn("1901", error)
        self.export(("band-audio", "noise-profile"), *GRID, *self.external, "--noise-range", "0:512")

    def test_profile_only_never_decodes_unrelated_target_samples(self):
        learned = self.export(("noise-profile",), *GRID, *self.external, *RANGE)
        self.source.write_bytes(reference(channels=2, count=1600, bad=511))
        self.assertEqual(self.export(("noise-profile",), *GRID, *self.external, *RANGE), learned)
        error = self.invoke(*GRID, *self.external, *RANGE, *FILTER, *PROFILE, code=1)
        self.assertIn("511", error)

    def test_force_protects_both_sources_and_peer_outputs(self):
        prior = self.root / "old.csv"
        prior.write_bytes(b"old report")
        options = (*GRID, *self.external, "--force", "--quiet", "--features", prior)
        for source in (self.source, self.room):
            for name in ("--noise-profile", "--band-audio", "--audio"):
                with self.subTest(source=source.name, flag=name):
                    self.invoke(*options, *(() if name == "--band-audio" else FILTER),
                                name, "./" + source.name, code=1)
        self.invoke(*options, *PROFILE, "--band-audio", "./learn.csv", code=1)
        self.invoke(*options, *PROFILE, *FILTER)
        self.assertNotEqual(prior.read_bytes(), b"old report")

    def test_reference_through_a_symbolic_link_protects_the_resolved_file(self):
        alias = self.root / "room link.wav"
        try:
            alias.symlink_to(self.room.name)
        except (OSError, NotImplementedError) as error:
            self.skipTest(f"symbolic links unavailable: {error}")
        opts = (*GRID, "--noise-file", alias)
        self.invoke(*opts, "--inspect")
        self.invoke(*opts, "--force", "--band-audio", self.room, *PROFILE, code=1)
        self.invoke(*GRID, *self.external, "--force", "--noise-profile", alias, *FILTER, code=1)

    def test_hard_linked_inputs_are_also_protected(self):
        for source in (self.source, self.room):
            alias = self.root / ("alias " + source.name)
            try:
                os.link(source, alias)
            except (OSError, NotImplementedError) as error:
                self.skipTest(f"hard links unavailable: {error}")
            self.invoke(*GRID, *self.external, "--force", "--noise-profile", alias, *FILTER, code=1)
            self.invoke(*GRID, *self.external, "--force", "--band-audio", alias, *PROFILE, code=1)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1)).resolve()
    unittest.main()
