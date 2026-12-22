"""Make the checked demonstration with Python's standard library and the CLI."""
import base64
import csv
import json
import math
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import wave
import zlib
import zipfile
import xml.etree.ElementTree as ET

RATE, FFT, HOP = 16000, 1024, 80
COUNT = 102400


def gate(t, duration, fade):
    return math.sin(math.pi / 2 * min(1, t / fade, (duration - t) / fade)) ** 2


def signal(t):
    """Two level references, two crossing chirps, then three harmonic calls."""
    sine = lambda cycles: math.sin(math.tau * cycles)
    if t < 0.95:
        return gate(t, 0.95, 0.045) * (0.5 * sine(750 * t) + 0.25 * sine(2250 * t))
    if 1.05 <= t < 3.45:
        u = t - 1.05
        return gate(u, 2.4, 0.09) * (0.52 * sine(600 * u + 1320 * u**2)
                                     + 0.29 * sine(6500 * u - 1000 * u**2))
    if 3.6 <= t < 6.3:
        repeat = int((t - 3.6) / 0.9)
        u = (t - 3.6) - repeat * 0.9
        if u < 0.78:
            cycles = (675 + 165 * repeat) * u + 112 * (1 - math.cos(math.pi * u / 0.78))
            return gate(u, 0.78, 0.16) * sum(
                level * sine(harmonic * cycles)
                for harmonic, level in enumerate((0.39, 0.23, 0.14, 0.085, 0.05), start=1)
            )
    return 0


def write_wave(path):
    samples = [round(signal(i / RATE) * 32768) for i in range(COUNT)]
    with wave.open(str(path), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(RATE)
        out.writeframes(struct.pack(f"<{COUNT}h", *samples))


def verify(peaks, png):
    with peaks.open(newline="") as file:
        rows = list(csv.DictReader(file))
    reference = [row for row in rows if int(row["frame"]) == 64]
    assert [int(row["bin"]) for row in reference] == [48, 144]
    assert [float(row["frequency_hz"]) for row in reference] == [750, 2250]
    for row, target in zip(reference, [0.5, 0.25]):
        assert abs(float(row["amplitude"]) - target) <= 1 / 32768
    header = png.read_bytes()[:24]
    assert header.startswith(b"\x89PNG\r\n\x1a\n")
    assert struct.unpack(">II", header[16:24]) == ((COUNT - FFT) // HOP + 1, FFT // 2 + 1)
    print("Frame 64 at 0.352 s")
    for row in reference:
        print(f"  bin {row['bin']:>3}   {float(row['frequency_hz']):>4.0f} Hz   "
              f"amplitude {float(row['amplitude']):.7f}   {float(row['dbfs']):.3f} dBFS")
    print("Verified reference tones and PNG dimensions.")


def verify_summary(binary, root, source):
    args = [binary, source, "--fft", "1024", "--hop", "256", "--end-s", "1", "--top", "2", "--summary"]
    raw = subprocess.check_output(args)
    summary = json.loads(raw)
    assert summary["selection"]["samples"] == 16000
    assert summary["stft"]["frames"] == 59 and summary["stft"]["ignored_tail_samples"] == 128
    assert [p["frequency_hz"] for p in summary["peaks"]] == [750, 2250]
    assert [p["bin"] for p in summary["peaks"]] == [48, 144]
    assert 1049.99 < summary["band"]["centroid_hz"] < 1050.01
    with wave.open(str(source), "rb") as f:
        data = struct.unpack("<16000h", f.readframes(16000))
    expected = math.sqrt(sum((v / 32768) ** 2 for v in data) / len(data))
    assert abs(summary["signal"]["rms"] - expected) < 1e-15
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        profile, stage = Path(tmp) / "summary-psd.csv", Path(tmp) / "summary.json"
        assert subprocess.check_output(args + ["--psd", profile, "--summary-file", stage]) == raw
        assert stage.read_bytes() == raw
        with profile.open(newline="") as file:
            total = math.fsum(float(row["mean_power"]) for row in csv.DictReader(file))
        assert abs(total - summary["band"]["mean_power"]) < 1e-15
        stage.replace(root / "summary.json")
    print("Verified the JSON summary against 16000 real samples and the complete Welch table.")


def verify_selection(binary, root, source):
    """Select the crossing scene, retaining the WAV timeline and original bins."""
    png, peaks = root / "crossing.png", root / "crossing.csv"
    subprocess.run([str(binary), str(source), "--fft", str(FFT), "--hop", str(HOP),
                    "--start-s", "1.25", "--end-s", "3.25", "--min-hz", "1000",
                    "--max-hz", "5500", "--top", "2", "--floor-db", "-72",
                    "--png", str(png), "--peaks", str(peaks), "--force"], check=True)
    with peaks.open(newline="") as file:
        rows = list(csv.DictReader(file))
    assert int(rows[0]["start_sample"]) == 20000 and float(rows[0]["time_s"]) == 1.282
    assert all(64 <= int(row["bin"]) <= 352 for row in rows)
    assert struct.unpack(">II", png.read_bytes()[16:24]) == (388, 289)
    print("Verified the 1.25 to 3.25 s selection and 1,000 to 5,500 Hz band.")


def verify_refinement(binary, root):
    """A 997.3 Hz tone lies between FFT bins. Keep both readings in the CSV."""
    source, peaks = root / "fractional.wav", root / "fractional.csv"
    samples = [round(16384 * math.sin(math.tau * 997.3 * i / RATE)) for i in range(FFT)]
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        staged = Path(tmp) / "new.wav"
        with wave.open(str(staged), "wb") as file:
            file.setnchannels(1)
            file.setsampwidth(2)
            file.setframerate(RATE)
            file.writeframes(struct.pack(f"<{FFT}h", *samples))
        staged.replace(source)
    subprocess.run([str(binary), str(source), "--fft", str(FFT), "--top", "1", "--refine",
                    "--peaks", str(peaks), "--force"], check=True)
    with peaks.open(newline="") as file:
        row, = csv.DictReader(file)
    assert int(row["bin"]) == 64 and float(row["frequency_hz"]) == 1000
    assert abs(float(row["estimated_hz"]) - 997.3) < 0.001
    assert abs(float(row["estimated_amplitude"]) - 0.5) < 0.00001
    print(f"Bin 64 at 1000 Hz, estimated {float(row['estimated_hz']):.5f} Hz "
          f"at amplitude {float(row['estimated_amplitude']):.7f}.")


def verify_peak_selection(binary, root):
    """A single sine has nine local maxima in this finely sampled band."""
    base = [str(binary), str(root / "fractional.wav"), "--window", "256", "--fft", "4096",
            "--hop", "64", "--min-hz", "600", "--max-hz", "1400", "--top", "12"]

    def measure(name, threshold, spacing):
        table = root / name
        subprocess.run([*base, "--prominence-db", str(threshold), "--peak-spacing-hz", str(spacing),
                        "--peaks", str(table), "--quiet", "--force"], check=True)
        with table.open(newline="") as file:
            return list(csv.DictReader(file))

    complete = measure("peak-contrast.csv", 0, 0)
    spaced = measure("peak-spaced.csv", 0, 150)
    isolated = measure("peak-isolated.csv", 30, 150)
    assert (len(complete), len(spaced), len(isolated)) == (117, 39, 13)
    for frame in range(13):
        original = [row for row in complete if int(row["frame"]) == frame]
        selected = [row for row in spaced if int(row["frame"]) == frame]
        assert len(original) == 9 and len(selected) == 3
        assert original[0] == selected[0] == isolated[frame]
        assert int(original[0]["bin"]) == 255 and float(original[0]["prominence_db"]) > 90
        assert max(float(r["prominence_db"]) for r in original[1:]) < 25
        assert sorted(int(r["bin"]) for r in selected) == [201, 255, 310]
    print("Verified 117 local maxima, 39 after spacing and 13 after prominence filtering.")


def verify_float(binary, root):
    """Two almost identical IEEE binary64 channels with a sub-PCM32 difference."""
    source = root / "floating.wav"
    peaks, mono = root / "float-side.csv", root / "float-side.wav"
    rate, count = 8192, 1024
    level = 2.0 ** -34
    raw = bytearray()
    for i in range(count):
        common = (0, .5, 0, -.5)[i % 4]
        side = level * math.sin(math.tau * (i % 16) / 16)
        raw.extend(struct.pack("<dd", common + side, common - side))
    fmt = struct.pack("<HHIIHHH", 3, 2, rate, rate * 16, 16, 64, 0)
    body = (b"WAVEfmt " + struct.pack("<I", len(fmt)) + fmt + b"fact" +
            struct.pack("<II", 4, count) + b"data" + struct.pack("<I", len(raw)) + raw)
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        staged = Path(tmp) / "floating.wav"
        staged.write_bytes(b"RIFF" + struct.pack("<I", len(body)) + body)
        staged.replace(source)
    base = [str(binary), str(source), "--allow-float", "--channel", "side", "--fft", str(count)]
    info = json.loads(subprocess.check_output([*base, "--inspect"]))
    assert info["input"]["encoding"] == "ieee_float" and info["input"]["bits_per_sample"] == 64
    subprocess.run([*base, "--floor-db", "-220", "--top", "1", "--peaks", str(peaks),
                    "--audio", str(mono), "--force", "--quiet"], check=True)
    with peaks.open(newline="") as file:
        row, = csv.DictReader(file)
    assert int(row["bin"]) == 64 and float(row["frequency_hz"]) == 512
    assert abs(float(row["amplitude"]) / level - 1) < 1e-6
    with wave.open(str(mono), "rb") as clip:
        assert clip.getnframes() == count and clip.getsampwidth() == 4
        assert clip.readframes(count) == bytes(count * 4)
    print(f"Found the 512 Hz side tone at {float(row['dbfs']):.4f} dBFS before PCM32 quantization.")


def verify_precise_audio(binary, root):
    precise, reopened = root / "precise-side.wav", root / "reopened.csv"
    subprocess.run([str(binary), str(root / "floating.wav"), "--allow-float", "--channel", "side",
                    "--float-audio", str(precise), "--force", "--quiet"], check=True)
    subprocess.run([str(binary), str(precise), "--allow-float", "--fft", "1024", "--floor-db", "-220",
                    "--top", "1", "--peaks", str(reopened), "--force", "--quiet"], check=True)
    assert reopened.read_bytes() == (root / "float-side.csv").read_bytes()
    assert precise.stat().st_size == 58 + 8 * 1024
    print("Reopened the binary64 mono WAV and recovered the original 512 Hz measurement exactly.")


def verify_reassignment(binary, root):
    """Measure an off-grid tone and localize a click from overlapping frames."""
    table = root / "assigned.csv"
    subprocess.run([str(binary), str(root / "fractional.wav"), "--fft", "1024", "--hop", "256",
                    "--top", "1", "--phase", "--reassign", "--peaks", str(table),
                    "--force", "--quiet"], check=True)
    with table.open(newline="") as file:
        row, = csv.DictReader(file)
    frequency = float(row["reassigned_hz"])
    assert int(row["bin"]) == 64 and float(row["frequency_hz"]) == 1000
    assert row["instant_hz"] == "" and abs(frequency - 997.3) < .001

    source, timeline = root / "click.wav", root / "click-time.csv"
    rate, position = 16384, 1555
    samples = [0] * 4096
    samples[position] = 26214
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        staged = Path(tmp) / "new.wav"
        with wave.open(str(staged), "wb") as file:
            file.setnchannels(1)
            file.setsampwidth(2)
            file.setframerate(rate)
            file.writeframes(struct.pack(f"<{len(samples)}h", *samples))
        staged.replace(source)
    subprocess.run([str(binary), str(source), "--fft", "512", "--hop", "64",
                    "--min-hz", "2048", "--max-hz", "2048", "--floor-db", "-90",
                    "--reassign", "--spectrum", str(timeline), "--force", "--quiet"], check=True)
    with timeline.open(newline="") as file:
        rows = list(csv.DictReader(file))
    active = [r for r in rows if r["reassigned_time_s"]]
    assert len(rows) == 57 and len(active) == 8
    assert len({r["time_s"] for r in active}) == len(active)
    for r in active:
        assert abs(float(r["reassigned_time_s"]) * rate - position) < 1e-8
        assert abs(int(r["start_sample"]) + float(r["reassigned_offset_samples"]) - position) < 1e-8
        assert abs(float(r["reassigned_hz"]) - 2048) < 1e-8
    print(f"Measured {frequency:.5f} Hz in the first frame. All eight click observations locate sample {position}.")


def verify_phase(binary, root):
    source, table = root / "fractional.wav", root / "phase-peaks.csv"
    subprocess.run([str(binary), str(source), "--fft", "256", "--hop", "64", "--top", "1",
                    "--peaks", str(table), "--phase", "--refine", "--force", "--quiet"], check=True)
    with table.open(newline="") as file:
        rows = list(csv.DictReader(file))
    assert len(rows) == 13 and rows[0]["instant_hz"] == ""
    assert all(int(row["bin"]) == 16 and float(row["frequency_hz"]) == 1000 for row in rows)
    assert all(-math.pi < float(row["phase_rad"]) <= math.pi for row in rows)
    worst = max(abs(float(row["instant_hz"]) - 997.3) for row in rows[1:])
    assert worst < .01
    print(f"Verified 12 phase advances on a 997.3 Hz tone, maximum error {worst:.6f} Hz.")


def verify_matrices(binary, root, source):
    amplitude, complex_file = root / "levels.npy", root / "phasors.npy"
    args = [str(binary), str(source), "--fft", "1024", "--hop", "80",
            "--start-sample", "5120", "--end-sample", "7104", "--min-hz", "500", "--max-hz", "2500"]
    raw = subprocess.check_output([*args, "--inspect"])
    plan = json.loads(raw)
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        staged = Path(tmp) / "grid.json"
        staged.write_bytes(raw)
        staged.replace(root / "grid.json")
    subprocess.run([*args, "--matrix", str(amplitude), "--complex-matrix", str(complex_file),
                    "--force", "--quiet"], check=True)
    assert (plan["selection"]["first_bin"], plan["selection"]["last_bin"]) == (32, 160)
    assert plan["stft"]["frames"] == 13 and plan["stft"]["first_center_s"] == .352
    a, z = amplitude.read_bytes(), complex_file.read_bytes()
    for key, data, width in (("amplitude", a, 8), ("complex", z, 16)):
        assert data[:10] == b"\x93NUMPY\x01\x00\x76\x00" and data[127] == 10
        assert b"(13, 129)" in data[:128]
        assert len(data) == plan["matrices"][key]["file_bytes"] == 128 + 13 * 129 * width
    for i in range(13 * 129):
        level, = struct.unpack_from("<d", a, 128 + i * 8)
        x, y = struct.unpack_from("<dd", z, 128 + i * 16)
        assert abs(level - math.hypot(x, y)) < 1e-15
        if i % 129 in (16, 112):
            assert abs(level - (.5 if i % 129 == 16 else .25)) < 1e-5
    archive = root / "session.npz"
    subprocess.run([*args, "--npz", str(archive), "--force", "--quiet"], check=True)
    with zipfile.ZipFile(archive) as arrays:
        assert arrays.testzip() is None and arrays.read("spectrum.npy") == z
        assert all(info.compress_type == zipfile.ZIP_DEFLATED for info in arrays.infolist())
        settings = json.loads(arrays.read("metadata.npy")[128:])
        assert settings["first_bin"] == 32 and settings["window_samples"] == 1024
        assert struct.unpack("<13Q", arrays.read("start_sample.npy")[128:]) == tuple(range(5120, 6160, 80))
        assert struct.unpack("<129I", arrays.read("bin.npy")[128:]) == tuple(range(32, 161))
        assert struct.unpack("<13d", arrays.read("time_s.npy")[128:])[0] == .352
        assert struct.unpack("<129d", arrays.read("frequency_hz.npy")[128:])[16] == 750
    print("Verified the compressed dataset and all four axes against the standalone complex matrix.")
    print("Validated 13 x 129 amplitude and complex NPY arrays against the two tone references.")


def verify_reassigned_image(binary, root, source):
    png, plot = root / "focused.png", root / "focused.svg"
    subprocess.run([str(binary), str(source), "--fft", str(FFT), "--hop", str(HOP),
                    "--floor-db", "-72", "--reassign-image", "--plot", str(plot), "--png", str(png),
                    "--force", "--quiet"], check=True)
    embedded = ET.parse(plot).find(".//{http://www.w3.org/2000/svg}image")
    body = embedded.attrib["{http://www.w3.org/1999/xlink}href"].split(",", 1)[1]
    assert base64.b64decode(body, validate=True) == png.read_bytes()

    def visible_bins(path, frame):
        # Inspect one column of the CLI's unfiltered 8-bit RGB scanlines.
        image = path.read_bytes()
        width, height = struct.unpack_from(">II", image, 16)
        assert (width, height) == (1268, 513)
        offset, data = 8, bytearray()
        while offset < len(image):
            size, name = struct.unpack_from(">I4s", image, offset)
            if name == b"IDAT":
                data.extend(image[offset + 8:offset + 8 + size])
            offset += 12 + size
        raw = zlib.decompress(data)
        stride = 1 + 3 * width
        assert len(raw) == height * stride and not any(raw[::stride])
        result = []
        for k in range(height):
            pos = (height - 1 - k) * stride + 1 + 3 * frame
            if raw[pos:pos + 3] != bytes((7, 12, 29)):
                result.append(k)
        return result

    assert visible_bins(root / "calls.png", 64) == [47, 48, 49, 143, 144, 145]
    assert visible_bins(png, 64) == [48, 144]
    print("Recovered the 750 Hz and 2250 Hz lines in two reassigned pixels at frame 64.")


def verify_log_plot(binary, root, source):
    plot = root / "octaves.svg"
    subprocess.run([str(binary), str(source), "--fft", str(FFT), "--hop", str(HOP),
                    "--min-hz", "250", "--floor-db", "-72", "--log-frequency",
                    "--plot", str(plot), "--force"], check=True)
    drawing = ET.parse(plot)
    labels = [n.text for n in drawing.iter("{http://www.w3.org/2000/svg}text")]
    assert all(str(250 * 2**i) in labels for i in range(6))
    assert any("logarithmic" in text for text in labels)
    print("Verified logarithmic plot spanning five octaves.")


def verify_display_levels(binary, root, source):
    quiet = root / "quiet.wav"
    subprocess.run([str(binary), str(source), "--start-s", "3.6", "--end-s", "6.3",
                    "--band-gain-db", "-90", "--band-audio", str(quiet), "--quiet", "--force"], check=True)
    base = [str(binary), str(quiet), "--fft", "512", "--hop", "64", "--floor-db", "-102", "--top", "1"]
    limits = ["--display-floor-db", "-138", "--ceiling-db", "-96"]
    image = json.loads(subprocess.check_output([*base, *limits, "--inspect"]))["image"]
    assert (image["floor_db"], image["ceiling_db"]) == (-138, -96)
    before, after = root / "quiet-before.csv", root / "quiet-peaks.csv"
    dark, bright, chart = root / "quiet-before.png", root / "quiet.png", root / "quiet.svg"
    subprocess.run([*base, "--png", str(dark), "--peaks", str(before),
                    "--force", "--quiet"], check=True)
    subprocess.run([*base, *limits, "--plot", str(chart), "--png", str(bright), "--peaks", str(after),
                    "--force", "--quiet"], check=True)
    assert before.read_bytes() == after.read_bytes()
    with after.open(newline="") as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == 434 and all(float(r["dbfs"]) >= -102 for r in rows)
    assert b"-102 to 0 dBFS" in dark.read_bytes() and b"-138 to -96 dBFS" in bright.read_bytes()
    png = ET.parse(chart).find(".//{*}image")
    encoded = png.get("{http://www.w3.org/1999/xlink}href").split(",", 1)[1]
    assert base64.b64decode(encoded, validate=True) == bright.read_bytes()
    print("Adjusted the display of a quiet recording and kept all 434 peak rows identical.")


def verify_waveform(binary, root, source):
    plot, table = root / "waveform.svg", root / "envelope.csv"
    subprocess.run([str(binary), str(source), "--waveform", str(plot), "--envelope", str(table),
                    "--force", "--quiet"], check=True)
    with table.open(newline="") as file:
        bins = list(csv.DictReader(file))
    assert len(bins) == 1152
    assert sum(int(b["samples"]) for b in bins) == COUNT
    assert set(int(b["samples"]) for b in bins) == {88, 89}
    loudest = max(bins, key=lambda b: float(b["rms"]))
    assert (int(loudest["start_sample"]), int(loudest["end_sample_exclusive"])) == (37156, 37245)
    assert abs(float(loudest["rms"]) - .566264464) < 1e-8
    highest = max(bins, key=lambda b: float(b["maximum"]))
    assert int(highest["maximum_sample"]) == 46611
    tree = ET.parse(plot)
    for name in ("extrema", "dc", "rms"):
        path = tree.find(f".//*[@id='{name}']").attrib["d"]
        assert path.count("H") == (2 if name == "extrema" else 1) * len(bins)
    print("Verified 1,152 waveform columns, local RMS maximum and highest positive sample.")


def verify_features(binary, root, source):
    def measure(name, *args):
        feature_file = root / name
        subprocess.run([str(binary), str(source), "--fft", str(FFT), "--hop", str(HOP),
                        "--features", str(feature_file), "--force", *args], check=True)
        with feature_file.open(newline="") as file:
            rows = list(csv.DictReader(file))
        assert len(rows) == 1268
        assert float(rows[194]["rms"]) == 0 and rows[194]["centroid_hz"] == ""
        return rows[64]

    full = measure("levels.csv")
    upper = measure("upper.csv", "--min-hz", "1000")
    for field in ("rms", "peak"):
        assert full[field] == upper[field]
    for row, power, centroid, rolloff in ((full, 0.15625, 1050, 2250), (upper, 0.03125, 2250, 2265.625)):
        assert abs(float(row["band_power"]) - power) < 0.00001
        assert abs(float(row["centroid_hz"]) - centroid) < 0.01
        assert float(row["rolloff_hz"]) == rolloff
    print("Verified full-band and upper-band features at 0.352 s plus a silent frame.")


def verify_tracks(binary, root, source):
    """Verify identities against the analytic chirps, including missing points."""
    table = root / "tracks.csv"
    subprocess.run([str(binary), str(source), "--fft", "512", "--hop", "128",
                    "--start-s", "1.15", "--end-s", "3.35", "--top", "2", "--floor-db", "-35",
                    "--track-step", "2", "--track-gap", "4", "--tracks", str(table),
                    "--plot", str(root / "trajectory.svg"), "--overlay-tracks", "2", "--force"],
                   check=True)
    observed = {1: [], 2: []}
    with table.open(newline="") as file:
        for row in csv.DictReader(file):
            key = int(row["track_id"])
            t = float(row["time_s"]) - 1.05
            frequency = 600 + 2640 * t if key == 1 else 6500 - 2000 * t
            # Hann center frequencies can land up to half a bin from these sweeps.
            assert abs(float(row["track_hz"]) - frequency) <= RATE / 512 / 2 + 1e-7
            series = observed[key]
            frame = int(row["frame"])
            assert int(row["point"]) == len(series) + 1
            assert int(row["gap"]) == (frame - series[-1] - 1 if series else 0)
            series.append(frame)
    for frames in observed.values():
        assert frames[0] == 0 and frames[-1] == 271
        assert len(frames) >= 268
    drawing = ET.parse(root / "trajectory.svg")
    paths = {int(p.get("data-track-id")): p for p in drawing.iter("{http://www.w3.org/2000/svg}path")
             if p.get("data-track-id")}
    assert set(paths) == set(observed)
    for key, frames in observed.items():
        path = paths[key]
        assert int(path.get("data-hits")) == len(frames)
        assert path.get("d").count("M") == 1 + sum(b > a + 1 for a, b in zip(frames, frames[1:]))
    print("Verified both crossing tracks and their SVG gaps over 272 frames.")


def verify_padded_grid(binary, root, source):
    svg, table = root / "padded.svg", root / "padded-tracks.csv"
    args = [str(binary), str(source), "--fft", "2048", "--window", "256", "--hop", "64",
            "--start-s", "1.15", "--end-s", "3.35", "--top", "2", "--floor-db", "-20"]
    plan = json.loads(subprocess.check_output(args + ["--inspect"]))["stft"]
    assert plan["window_samples"] == 256 and plan["zero_padding_per_frame"] == 1792
    assert plan["frames"] == 547 and plan["bins"] == 1025 and plan["bin_hz"] == 7.8125
    subprocess.run(args + ["--tracks", str(table), "--plot", str(svg), "--track-gap", "8",
                           "--overlay-tracks", "2", "--force", "--quiet"], check=True)
    with table.open(newline="") as file:
        rows = list(csv.DictReader(file))
    assert set(int(row["track_id"]) for row in rows) == {1, 2}
    for track in (1, 2):
        path = [r for r in rows if int(r["track_id"]) == track]
        assert int(path[0]["frame"]) == 0 and int(path[-1]["frame"]) == 546
        assert len(path) > 530
        for row in path:
            t = float(row["time_s"])
            up, down = 600 + 2640 * (t - 1.05), 6500 - 2000 * (t - 1.05)
            if abs(up - down) >= 250:
                assert abs(float(row["track_hz"]) - (up if track == 1 else down)) < 7.8125
    assert "Window 256" in svg.read_text(encoding="utf-8")
    print("Tracked both crossing chirps with a 256-sample Hann and a 2,048-point FFT over 547 frames.")


def verify_pitch(binary, root):
    # At this rate and FFT length, the second harmonic is exactly bin 55.
    n, rate = 2048, 16384
    high_note = 440 * 2 ** ((61 + 0.17 - 69) / 12)  # C#4, 17 cents sharp
    samples = []
    for i in range(2 * n):
        phase = math.tau * 220 * i / rate
        value = 0.23 * math.sin(phase) + 0.52 * math.sin(2 * phase) + 0.12 * math.sin(3 * phase)
        samples.append(round(value * 32768))
    samples.extend([0] * n)
    samples.extend(round(20000 * math.sin(math.tau * high_note * i / rate)) for i in range(2 * n))
    source, notes, peaks = [root / name for name in ("notes.wav", "notes.csv", "note-peaks.csv")]
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        staged = Path(tmp) / "notes.wav"
        with wave.open(str(staged), "wb") as out:
            out.setnchannels(1)
            out.setsampwidth(2)
            out.setframerate(rate)
            out.writeframes(struct.pack(f"<{len(samples)}h", *samples))
        staged.replace(source)
    subprocess.run([str(binary), str(source), "--fft", str(n), "--hop", str(n),
                    "--pitch", str(notes), "--pitch-low", "80", "--pitch-high", "600",
                    "--top", "1", "--peaks", str(peaks), "--force"], check=True)
    with notes.open(newline="") as file:
        rows = list(csv.DictReader(file))
    with peaks.open(newline="") as file:
        first = next(csv.DictReader(file))
    assert float(first["frequency_hz"]) == 440
    assert [row["note"] for row in rows] == ["A3", "A3", "", "C#4", "C#4"]
    assert all(abs(float(row["pitch_hz"]) - 220) < 0.1 for row in rows[:2])
    assert all(abs(float(row["cents"]) - 17) < 0.5 for row in rows[-2:])
    assert rows[2]["pitch_hz"] == "" and rows[2]["clarity"] == ""
    print("Verified 220 Hz pitch beneath the 440 Hz peak, silence and C#4 at +17 cents.")


def write_cues(source, path):
    # Deliberately unsorted, with a repeated offset and an end marker.
    points = [(90, 6144), (0, 10240), (22, 4096), (7, 0), (4, 8192), (15, 6144)]
    data = source.read_bytes()
    table = struct.pack("<I", len(points))
    for order, (cue_id, offset) in enumerate(points):
        table += struct.pack("<II4sIII", cue_id, order, b"data", 0, 0, offset)
    chunk = struct.pack("<4sI", b"cue ", len(table)) + table
    path.write_bytes(b"RIFF" + struct.pack("<I", len(data) - 8 + len(chunk)) + data[8:] + chunk)


def verify_cues(binary, root):
    source, table, window, clip, pitch = (root / name for name in (
        "cue-notes.wav", "cues.csv", "cue-window.csv", "cue-note.wav", "cue-pitch.csv"))
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        staged = Path(tmp) / "cue-notes.wav"
        write_cues(root / "notes.wav", staged)
        staged.replace(source)
    subprocess.run([binary, source, "--cues", table, "--force", "--quiet"], check=True)
    selection = [binary, source, "--start-cue", "90", "--end-cue", "0",
                 "--fft", "2048", "--hop", "2048"]
    report = json.loads(subprocess.check_output(selection + ["--inspect"]))
    assert (report["input"]["cue_count"], report["csv"]["cue_rows"]) == (6, 4)
    subprocess.run(selection + ["--cues", window, "--audio", clip, "--pitch", pitch,
                                "--force", "--quiet"], check=True)
    with table.open(newline="") as file:
        assert [int(r["cue_id"]) for r in csv.DictReader(file)] == [7, 22, 15, 90, 4, 0]
    with window.open(newline="") as file:
        rows = list(csv.DictReader(file))
        assert [int(r["selection_sample"]) for r in rows] == [0, 0, 2048, 4096]
        assert [int(r["cue_id"]) for r in rows] == [15, 90, 4, 0]
    with pitch.open(newline="") as file:
        assert [r["note"] for r in csv.DictReader(file)] == ["C#4", "C#4"]
    with wave.open(str(source), "rb") as original, wave.open(str(clip), "rb") as cut:
        original.setpos(6144)
        assert cut.getnframes() == 4096 and cut.getsampwidth() == 4
        expected = struct.unpack("<4096h", original.readframes(4096))
        assert struct.unpack("<4096i", cut.readframes(4096)) == tuple(x << 16 for x in expected)
    print("Verified a 4096-sample C#4 clip and four cue points including its end.")


def verify_copied_cues(binary, root):
    source = root / "cue-notes.wav"
    clip, table = root / "marked-note.wav", root / "rebased.csv"
    args = [binary, source, "--start-cue", "90", "--end-cue", "0", "--copy-cues"]
    report = json.loads(subprocess.check_output(args + ["--inspect"]))["audio"]
    subprocess.run(args + ["--audio", clip, "--force", "--quiet"], check=True)
    subprocess.run([binary, clip, "--cues", table, "--force", "--quiet"], check=True)
    assert report["cue_count"] == 4 and report["file_bytes"] == clip.stat().st_size == 16536
    with table.open(newline="") as file:
        rows = list(csv.DictReader(file))
        assert [(int(r["cue_id"]), int(r["sample"])) for r in rows] == [
            (15, 0), (90, 0), (4, 2048), (0, 4096)]
        assert all(r["sample"] == r["position"] for r in rows)
    with wave.open(str(clip), "rb") as marked, wave.open(str(root / "cue-note.wav"), "rb") as plain:
        assert marked.readframes(4096) == plain.readframes(4096)
    print("Verified PCM identity, file size and four rebased cue points after reopening the clip.")


def write_chords(path):
    """A C, G, Am, F progression with a quarter-second rest after each triad."""
    rate = 8192
    keys = ((60, 64, 67), (67, 71, 74), (69, 72, 76), (65, 69, 72))
    samples = []
    sounding = 3*rate//4
    for chord in keys:
        hz = [440 * 2**((key - 69)/12) for key in chord]
        for i in range(sounding):
            envelope = min(1, i/128, (sounding - 1 - i)/128)
            x = sum(a * math.sin(math.tau * f * i / rate)
                    for a, f in zip((.32, .24, .2), hz))
            samples.append(round(x * 32768 * envelope))
        samples.extend([0] * (rate - sounding))
    with wave.open(str(path), "wb") as wav:
        wav.setparams((1, 2, rate, len(samples), "NONE", "uncompressed"))
        wav.writeframes(struct.pack(f"<{len(samples)}h", *samples))


def verify_batch(binary, root):
    """Resolve one duration grid at two rates and match standalone runs."""
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        where = Path(tmp)
        cases = {"calls.wav": (400, 512, 160), "chords.wav": (204, 256, 82)}
        for name in cases:
            (where / name).write_bytes((root / name).read_bytes())
        grid = ["--window-ms", "25", "--hop-ms", "10", "--fft", "auto"]
        subprocess.run([binary, "--batch", where, *grid, "--quiet",
                        "--summary-file", where / "{name}.json", "--force",
                        "--batch-report", root / "batch.json"], check=True)
        report = json.loads((root / "batch.json").read_bytes())
        assert report["exit_code"] == 0 and report["counts"]["ok"] == len(cases)
        assert [entry["name"] for entry in report["files"]] == list(cases)
        assert all(entry["status"] == "ok" for entry in report["files"])
        for name, expected in cases.items():
            data = (where / (name + ".json")).read_bytes()
            assert data == subprocess.check_output([binary, where / name, *grid, "--summary"])
            stft = json.loads(data)["stft"]
            assert (stft["window_samples"], stft["fft"], stft["hop"]) == expected
        for flag, key in (("--inspect", "plan"), ("--summary", "summary")):
            data = json.loads(subprocess.check_output([binary, "--batch", where, *grid, flag]))
            assert data["counts"] == report["counts"] and data["exit_code"] == 0
            for row in data["files"]:
                expected = subprocess.check_output([binary, where / row["name"], *grid, flag])
                assert row[key] == json.loads(expected)
    print("Verified batch reports, inspection and summaries at 16 kHz and 8192 Hz.")


def verify_chroma(binary, root):
    source, output = root / "chords.wav", root / "chroma.csv"
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        stage = Path(tmp) / source.name
        write_chords(stage)
        stage.replace(source)
    grid = [binary, source, "--fft", "4096", "--window", "2048", "--hop", "512",
            "--min-hz", "100", "--max-hz", "1100"]
    subprocess.run([*grid, "--chroma", output, "--force", "--quiet"], check=True)
    with output.open(newline="") as file:
        rows = list(csv.DictReader(file))
    assert len(rows) == 61
    names = list(rows[0])[6:]
    for index, triad in enumerate(("CEG", "GBD", "ACE", "FAC")):
        active, rest = rows[16*index+4], rows[16*index+12]
        assert active["dominant"] == triad[0]
        strongest = sorted(names, key=lambda name: -float(active[name]))[:3]
        assert set(strongest) == set(triad)
        assert abs(float(active["power"]) - .1) < .00002
        assert rest["dominant"] == rest["share"] == "" and float(rest["power"]) == 0
    assert all(math.isclose(sum(float(row[k]) for k in names), float(row["power"]),
                            rel_tol=1e-14) for row in rows)
    print("Verified four synthetic triads, 61 chroma frames and four silent gaps.")

    triads = root / "triads.csv"
    subprocess.run([*grid, "--triads", triads, "--quiet", "--force"], check=True)
    with triads.open(newline="") as file:
        scores = list(csv.DictReader(file))
    assert len(scores) == len(rows)
    for i, name in enumerate(("C", "G", "Am", "F")):
        active, rest = scores[16*i+4], scores[16*i+12]
        assert active["detected"] == "1" and active["chord"] == name
        assert rest["detected"] == "0" and rest["chord"] == ""
    for measured, ref in zip(scores, rows):
        assert measured["power"] == ref["power"]
        if measured["detected"] == "1":
            assert float(measured["coverage"]) >= .70
            assert float(measured["margin"]) >= .08
            assert float(measured["weakest"]) >= .10
    print("Verified major and minor chord labels, rejected rests and all 61 score rows.")

    chords, labels = root / "chords.csv", root / "chords.txt"
    subprocess.run([*grid, "--chords", chords, "--chord-labels", labels, "--quiet", "--force"], check=True)
    with chords.open(newline="") as file:
        spans = list(csv.DictReader(file))
    assert [s["chord"] for s in spans] == ["C", "G", "Am", "F"]
    lines = labels.read_text(encoding="ascii").splitlines()
    assert len(lines) == 4
    for i, (span, line) in enumerate(zip(spans, lines), 1):
        start, end, text = line.split("\t")
        assert text == f"Chord {i} ({span['chord']})"
        assert float(start) == int(span["start_sample"]) / 8192
        assert float(end) == int(span["end_sample_exclusive"]) / 8192
        subset = scores[int(span["first_frame"]):int(span["last_frame"]) + 1]
        assert len(subset) == int(span["detected_frames"])
        assert all(s["chord"] == span["chord"] for s in subset)
        for key in ("coverage", "margin", "weakest"):
            mean = math.fsum(float(s[key]) for s in subset) / len(subset)
            assert abs(mean - float(span["mean_" + key])) < 1e-14
    print("Matched four chord intervals to their frame scores, sample bounds and editor labels.")

    png, plot = root / "chroma.png", root / "chroma.svg"
    grid[grid.index("--hop") + 1] = "64"
    subprocess.run([*grid, "--display-floor-db", "-34", "--ceiling-db", "-10",
                    "--chroma-png", png, "--chroma-plot", plot, "--force", "--quiet"], check=True)
    content = png.read_bytes()
    assert struct.unpack(">II", content[16:24]) == (481, 12)
    svg = ET.parse(plot)
    picture = svg.find(".//{http://www.w3.org/2000/svg}image")
    data = picture.attrib["{http://www.w3.org/1999/xlink}href"].split(",", 1)[1]
    assert base64.b64decode(data, validate=True) == content
    labels = [next(group.iter("{http://www.w3.org/2000/svg}text")).text
              for group in svg.iter() if "data-class" in group.attrib]
    assert labels == [name.replace("_sharp", "#") for name in names]
    print("Verified twelve pitch-class labels and a 481 by 12 embedded chromagram.")


def write_melody(path):
    rate, size = 16384, 2048
    score = ([(57, c) for c in (-4, -2, 0)] + [None] + [(57, 2), (57, 4)]
             + [(60, -7)] * 3 + [(65, 0)] + [(64, 12)] * 4 + [None] * 2 + [(67, 1)] * 3)
    samples = []
    phase = 0
    for j, note in enumerate(score):
        if note is None:
            samples.extend([0] * size)
            continue
        key, cents = note
        frequency = 442 * 2 ** ((key - 69 + cents / 100) / 12)
        attack = j == 0 or score[j-1] is None or score[j-1][0] != key
        release = j+1 == len(score) or score[j+1] is None or score[j+1][0] != key
        for i in range(size):
            level = min(1, i / 48 if attack else 1, (size - i) / 48 if release else 1)
            value = .37 * math.sin(phase) + .19 * math.sin(2 * phase)
            samples.append(round(32768 * value * level))
            phase = (phase + math.tau * frequency / rate) % math.tau
    with wave.open(str(path), "wb") as wav:
        wav.setparams((1, 2, rate, len(samples), "NONE", "uncompressed"))
        wav.writeframes(struct.pack(f"<{len(samples)}h", *samples))


def verify_notes(binary, root):
    source, pitch, notes, labels = [root / name for name in
                                    ("melody.wav", "melody-pitch.csv", "melody.csv", "melody.txt")]
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        stage = Path(tmp) / "melody.wav"
        write_melody(stage)
        stage.replace(source)
    args = [str(binary), str(source), "--fft", "2048", "--hop", "2048"]
    plan = json.loads(subprocess.check_output([*args, "--note-min", "2", "--inspect"]))
    assert plan["csv"]["note_rows_upper_bound"] == 9
    subprocess.run([*args, "--pitch-low", "100", "--pitch-high", "600", "--a4-hz", "442",
                    "--pitch", str(pitch), "--note-min", "2", "--note-gap", "1", "--notes", str(notes),
                    "--note-labels", str(labels), "--force", "--quiet"], check=True)
    with pitch.open(newline="") as f:
        pitches = list(csv.DictReader(f))
    assert len(pitches) == 19 and pitches[3]["note"] == "" and pitches[9]["note"] == "F4"
    with notes.open(newline="") as f:
        rows = list(csv.DictReader(f))
    lines = labels.read_text().splitlines()
    assert len(rows) == len(lines) == 4
    for i, (name, first, end, hits, cents) in enumerate([
            ("A3", 0, 6, 5, 0), ("C4", 6, 9, 3, -7), ("E4", 10, 14, 4, 12), ("G4", 16, 19, 3, 1)]):
        row = rows[i]
        assert row["note"] == name and int(row["voiced_frames"]) == hits
        assert int(row["start_sample"]) == first * 2048 and int(row["end_sample_exclusive"]) == end * 2048
        assert abs(float(row["mean_cents"]) - cents) < .5
        assert lines[i] == f"{first / 8:.12f}\t{end / 8:.12f}\tNote {i + 1} ({name})"
    print("Verified four notes and labels with A4 at 442 Hz, one bridged rest and one rejected F4.")


def verify_midi(binary, root):
    target = root / "melody.mid"
    subprocess.run([str(binary), str(root / "melody.wav"), "--fft", "2048", "--hop", "2048",
                    "--pitch-low", "100", "--pitch-high", "600", "--a4-hz", "442",
                    "--note-min", "2", "--note-gap", "1", "--midi", str(target), "--midi-bpm", "120",
                    "--quiet", "--force"], check=True)
    # Handwritten event sequence at 1,920 ticks per second. Delta 1,440
    # encodes as 8b20 and the two rests span 240 and 480 ticks.
    events = bytes.fromhex("""
        00 ff 51 03 07 a1 20
        00   90 39 60   8b20 80 39 00
        00   90 3c 60   8550 80 3c 00
        8170 90 40 60   8740 80 40 00
        8360 90 43 60   8550 80 43 00
        00 ff 2f 00
    """)
    header = struct.pack(">4sIHHH4sI", b"MThd", 6, 0, 1, 960, b"MTrk", len(events))
    assert target.read_bytes() == header + events
    print("Verified all MIDI events, two rests and the end of the track at tick 4,560.")


def write_distortion(path):
    """Three 24-bit frames, one off-grid test tone, two distortion levels."""
    rate, size = 48000, 4096
    raw = bytearray()
    for frame, (scale, extra) in enumerate(((1, 0), (1, .01), (.1, 0))):
        for i in range(frame * size, (frame + 1) * size):
            angle = math.tau * 997.3 * i / rate
            x = .015625 + .5 * math.cos(angle + .2)
            x += scale * (.004 * math.sin(2 * angle - .1) + .003 * math.cos(3 * angle + .5))
            x += extra * math.sin(math.tau * 12000 * i / rate)
            raw.extend(round(x * (1 << 23)).to_bytes(3, "little", signed=True))
    with wave.open(str(path), "wb") as wav:
        wav.setparams((1, 3, rate, 3 * size, "NONE", "uncompressed"))
        wav.writeframes(raw)


def verify_harmonics(binary, root):
    source = root / "distortion.wav"
    with tempfile.TemporaryDirectory(dir=root) as temp:
        stage = Path(temp) / "distortion.wav"
        write_distortion(stage)
        stage.replace(source)
    args = [str(binary), str(source), "--fft", "4096", "--hop", "4096"]
    plan = json.loads(subprocess.check_output(args + ["--fundamental-hz", "997.3", "--inspect"]))
    assert plan["csv"]["harmonic_rows"] == 15

    def fit(name, options):
        target = root / name
        subprocess.run([*args, *options, "--harmonics", str(target), "--quiet", "--force"], check=True)
        with target.open(newline="") as f:
            result = list(csv.DictReader(f))
        assert len(result) == 15
        return result

    rows = fit("harmonics.csv", ["--fundamental-hz", "997.3", "--harmonic-count", "5"])
    wrong = fit("mistuned.csv", ["--fundamental-hz", "1000"])
    for start, scale in ((0, 1), (10, .1)):
        for i, target in enumerate((.5, .004 * scale, .003 * scale, 0, 0)):
            assert abs(float(rows[start + i]["amplitude"]) - target) < 1e-8
        assert abs(float(rows[start]["thd"]) - .01 * scale) < 1e-8
        assert abs(float(rows[start]["dc_offset"]) - .015625) < 1e-8
        assert float(rows[start]["residual_rms"]) < 4e-8
    assert abs(float(rows[5]["residual_rms"]) - .01 / math.sqrt(2)) < 1e-8
    assert abs(float(rows[5]["thd"]) - .01) < 2e-7
    assert float(wrong[0]["residual_rms"]) > .14
    assert abs(float(wrong[0]["thd"]) - .01) > .002
    print("Verified 1% and 0.1% THD, 12 kHz interference and a 2.7 Hz reference error.")


def verify_stereo(binary, root):
    """The same tone appears with matching, opposite, shifted and missing R."""
    n, rate = 1024, 16384
    tone = [round(16384 * math.sin(math.tau * 512 * i / rate)) for i in range(n)]
    zero = [0] * n
    blocks = [(tone, tone), (tone, [-s for s in tone]), (tone, tone[8:] + tone[:8]),
              (tone, zero), (zero, zero)]
    source, table, peaks = [root / p for p in ("balance.wav", "balance.csv", "side-peaks.csv")]
    audio = b"".join(struct.pack("<hh", l, r) for a, b in blocks for l, r in zip(a, b))
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        staged = Path(tmp) / source.name
        with wave.open(str(staged), "wb") as wavefile:
            wavefile.setnchannels(2)
            wavefile.setsampwidth(2)
            wavefile.setframerate(rate)
            wavefile.writeframes(audio)
        staged.replace(source)
    subprocess.run([str(binary), str(source), "--fft", str(n), "--hop", str(n),
                    "--channel", "side", "--stereo", str(table), "--peaks", str(peaks),
                    "--top", "1", "--floor-db", "-70", "--force"], check=True)
    with table.open(newline="") as file:
        rows = list(csv.DictReader(file))
    with peaks.open(newline="") as file:
        picked = list(csv.DictReader(file))
    assert len(rows) == 5
    assert [(int(r["frame"]), float(r["frequency_hz"])) for r in picked] == [
        (1, 512), (2, 512), (3, 512)]
    assert float(rows[1]["mid_rms"]) == 0
    assert abs(float(rows[1]["side_rms"]) - 0.5 / math.sqrt(2)) < 1e-5
    for i, r in enumerate((1.0, -1.0, 0.0)):
        assert abs(float(rows[i]["correlation"]) - r) < 1e-14
    assert [float(row["side_fraction"]) for row in rows[:4]] == [0, 1, .5, .5]
    assert rows[3]["correlation"] == rows[4]["correlation"] == rows[4]["side_fraction"] == ""
    print("Verified full mono cancellation, a 512 Hz side tone and undefined stereo measures.")


def verify_delay(binary, root):
    """A zero-mean pulse, offset in time, with unrelated DC in each channel."""
    source, table = root / "alignment.wav", root / "delay.csv"
    n, rate = 512, 16000
    pulse = [9000, -13000, 5000, 11000, -3000, -9000]
    assert sum(pulse) == 0

    def channel(dc, amplitude, lags):
        data = [dc] * n
        for lag in lags:
            for i, code in enumerate(pulse):
                data[230 + lag + i] += amplitude * code
        return data

    pairs = [(1, [0]), (1, [12]), (1, [-20]), (-1, [9]), (1, [-16, 16]), (1, [])]
    left = channel(1800, 2, [0])
    payload = b"".join(struct.pack("<hh", l, r) for sign, delays in pairs
                       for l, r in zip(left, channel(-400, sign, delays)))
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        staged = Path(tmp) / source.name
        with wave.open(str(staged), "wb") as file:
            file.setparams((2, 2, rate, 0, "NONE", "not compressed"))
            file.writeframes(payload)
        staged.replace(source)
    subprocess.run([str(binary), str(source), "--fft", str(n), "--hop", str(n),
                    "--max-lag", "32", "--delay", str(table), "--force", "--quiet"], check=True)
    with table.open(newline="") as file:
        rows = list(csv.DictReader(file))
    assert len(rows) == len(pairs)
    for row, (lag, corr) in zip(rows, [(0, 1), (12, 1), (-20, 1), (9, -1), (-16, math.sqrt(.5))]):
        assert int(row["lag_samples"]) == lag and float(row["lag_ms"]) == lag * 1000 / rate
        assert abs(float(row["correlation"]) - corr) < 1e-12
    assert abs(float(rows[4]["runner_up_abs"]) - math.sqrt(.5)) < 1e-12
    assert all(rows[5][key] == "" for key in ("lag_samples", "lag_ms", "correlation", "runner_up_abs"))
    print("Verified positive and negative stereo lag, reversed polarity, tied echoes and missing signal.")


def verify_sync(binary, root):
    source = root / "alignment.wav"
    base = [binary, source, "--channel", "2", "--reference", source,
            "--reference-channel", "1", "--fft", "512", "--max-lag", "32", "--force", "--quiet"]

    def measure(name, *flags):
        table = root / name
        subprocess.run([*base, *flags, "--compare-frames", table], check=True)
        with table.open(newline="") as file:
            return list(csv.DictReader(file))

    rows = measure("sync.csv", "--hop", "512")
    assert len(rows) == 6 and rows[1]["lag_samples"] == "12" and rows[1]["lag_ms"] == "0.75"
    assert rows[3]["lag_samples"] == "9" and float(rows[3]["lag_correlation"]) == -1
    assert abs(float(rows[4]["lag_correlation"]) - float(rows[4]["runner_up_abs"])) < 1e-12
    assert rows[5]["lag_samples"] == rows[5]["correlation"] == ""
    aligned, = measure("sync-trimmed.csv", "--start-sample", "524", "--end-sample", "1024",
                       "--reference-start", "512")
    assert aligned["valid_samples"] == "500" and aligned["lag_samples"] == "0"
    assert abs(float(aligned["correlation"]) - 1) < 1e-12
    assert 0 < float(aligned["difference_rms"]) < float(rows[1]["difference_rms"])
    print("Aligned the delayed pulse using input sample 524 and reference sample 512.")


def verify_alignment(binary, root):
    """Use frame 3 of the delay demo. Correct both timing and polarity."""
    source, copy = root / "alignment.wav", root / "aligned.wav"
    report = root / "aligned-delay.csv"
    with (root / "delay.csv").open(newline="") as file:
        row = list(csv.DictReader(file))[3]
    assert int(row["lag_samples"]) == 9 and abs(float(row["correlation"]) + 1) < 1e-12
    start = int(row["start_sample"])
    flags = ["--start-sample", str(start), "--end-sample", str(start + 512),
             "--lag-samples", row["lag_samples"], "--invert-right"]
    plan = json.loads(subprocess.check_output([str(binary), str(source), *flags, "--inspect"]))
    info = plan["aligned_audio"]
    assert (info["left_start_sample"], info["right_start_sample"]) == (1536, 1545)
    assert info["samples"] == 503 and info["file_bytes"] == 44 + 8 * 503
    subprocess.run([str(binary), str(source), *flags, "--aligned-audio", str(copy),
                    "--quiet", "--force"], check=True)
    assert copy.stat().st_size == info["file_bytes"]
    with wave.open(str(copy), "rb") as file:
        assert file.getnframes() == 503 and file.getsampwidth() == 4 and file.getnchannels() == 2
        assert all(l - 1800 * 65536 == 2 * (r - 400 * 65536)
                   for l, r in struct.iter_unpack("<ii", file.readframes(503)))
    subprocess.run([str(binary), str(copy), "--fft", "512", "--max-lag", "32",
                    "--delay", str(report), "--quiet", "--force"], check=True)
    with report.open(newline="") as file:
        fixed, = csv.DictReader(file)
    assert int(fixed["lag_samples"]) == 0 and abs(float(fixed["correlation"]) - 1) < 1e-12
    print("Verified all 503 corrected stereo pairs, zero residual lag and matching polarity.")


def verify_coherence(binary, root):
    # Components use distinct powers of two, so the odd harmonics caused by
    # integer rounding cannot coincide with another reference frequency.
    source, table = root / "phase.wav", root / "coherence.csv"
    rate, n = 8192, 256
    data = bytearray()
    for frame in range(8):
        for i in range(n):
            phase = math.tau * i / rate
            a = round(2500 * math.cos(256 * phase))
            b = round(5000 * math.cos(512 * phase))
            c = round(5000 * math.cos(1024 * phase))
            lagged = round(5000 * math.sin(1024 * phase))
            d = round(5000 * math.cos(2048 * phase))
            left = 2 * a + b + c + d
            right = a - b + lagged + (d if frame % 2 else -d)
            data.extend(struct.pack("<hh", left, right))
    with tempfile.TemporaryDirectory(dir=root) as folder:
        temp = Path(folder) / source.name
        with wave.open(str(temp), "wb") as out:
            out.setparams((2, 2, rate, 0, "NONE", "not compressed"))
            out.writeframes(data)
        temp.replace(source)
    subprocess.run([str(binary), str(source), "--fft", str(n), "--hop", str(n),
                    "--min-hz", "256", "--max-hz", "2048", "--coherence", str(table),
                    "--force", "--quiet"], check=True)
    with table.open(newline="") as file:
        rows = {int(r["frequency_hz"]): r for r in csv.DictReader(file)}
    assert len(rows) == 57 and all(int(r["frames"]) == 8 for r in rows.values())
    for frequency, phase in ((256, 0), (512, 180), (1024, -90)):
        assert abs(float(rows[frequency]["phase_deg"]) - phase) < 1e-9
        assert abs(float(rows[frequency]["coherence"]) - 1) < 1e-12
    ratio = float(rows[256]["right_psd_per_hz"]) / float(rows[256]["left_psd_per_hz"])
    assert abs(ratio - .25) < 1e-12
    assert float(rows[2048]["coherence"]) < 1e-20 and rows[2048]["phase_deg"] == ""
    print("Verified level changes, reversed polarity, a quarter-cycle lag and incoherent polarity flips.")


def verify_rf64(binary, root, source):
    """A small RF64 containing a steady portion of the ordinary RIFF example."""
    with wave.open(str(source), "rb") as inp:
        inp.setpos(4096)
        samples = inp.readframes(3072)
    fmt = struct.pack("<4sIHHIIHH", b"fmt ", 16, 1, 1, RATE, RATE * 2, 2, 16)
    body = fmt + struct.pack("<4sI", b"data", 0xffffffff) + samples
    sizes = struct.pack("<4sIQQQI", b"ds64", 28, 40 + len(body), len(samples), 3072, 0)
    recording = root / "field.wav"
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        staged = Path(tmp) / recording.name
        staged.write_bytes(b"RF64\xff\xff\xff\xffWAVE" + sizes + body)
        staged.replace(recording)
    table = root / "rf64-peaks.csv"
    cmd = [str(binary), str(recording), "--fft", "1024", "--hop", "1024",
           "--start-sample", "512", "--end-sample", "2560", "--top", "2"]
    report = json.loads(subprocess.check_output(cmd + ["--inspect"]))
    assert report["input"]["container"] == "RF64"
    assert report["selection"]["samples"] == 2048
    subprocess.run(cmd + ["--peaks", str(table), "--force"], check=True)
    with table.open(newline="") as file:
        rows = list(csv.DictReader(file))
    assert [int(r["start_sample"]) for r in rows] == [512, 512, 1536, 1536]
    assert [float(r["frequency_hz"]) for r in rows] == [750, 2250] * 2
    assert all(abs(float(r["amplitude"]) - v) < 1e-5
               for r, v in zip(rows, [.5, .25] * 2))
    print("Verified two RF64 windows selected by exact sample index.")


def verify_events(binary, root, source):
    table, labels = root / "high-calls.csv", root / "high-calls.txt"
    plot, waveform = root / "marked.svg", root / "marked-wave.svg"
    cmd = [str(binary), str(source), "--fft", "512", "--hop", "80", "--start-s", "3.5",
           "--min-hz", "2000", "--max-hz", "7500", "--event-db", "-32",
           "--event-min", "4", "--event-gap", "3", "--events", str(table),
           "--labels", str(labels), "--plot", str(plot), "--waveform", str(waveform), "--mark-events"]
    subprocess.run(cmd + ["--force"], check=True)
    with table.open(newline="") as file:
        rows = list(csv.DictReader(file))
    assert len(rows) == 3
    for i, row in enumerate(rows):
        expected = 3.6 + .9 * i
        assert int(row["event_id"]) == i + 1
        assert expected < float(row["start_s"]) < expected + .08
        assert expected + .70 < float(row["end_s"]) < expected + .78
        assert int(row["active_frames"]) > 130
        assert 2000 <= float(row["peak_hz"]) <= 7500
        samples = int(row["end_sample_exclusive"]) - int(row["start_sample"])
        assert samples / RATE == float(row["duration_s"])
    assert int(rows[0]["start_sample"]) == 58376
    assert int(rows[0]["end_sample_exclusive"]) == 69336
    expected = [f"{float(r['start_s']):.12f}\t{float(r['end_s']):.12f}\t"
                f"Event {r['event_id']} ({r['peak_hz']} Hz)" for r in rows]
    assert labels.read_text(encoding="ascii").splitlines() == expected
    for path, axis in ((plot, "frames"), (waveform, "samples")):
        strip = ET.parse(path).find(".//*[@id='events']")
        assert strip.get("data-axis") == axis and strip.get("data-count") == "3"
        boxes = strip.findall(".//*[@data-first-id]")
        assert len(boxes) == 3
        for box, row in zip(boxes, rows):
            assert box.get("data-first-id") == box.get("data-last-id") == row["event_id"]
            if axis == "frames":
                bounds = int(row["first_frame"]), int(row["last_frame"]) + 1
            else:
                bounds = int(row["start_sample"]) - 56000, int(row["end_sample_exclusive"]) - 56000
            assert (int(box.get("data-start")), int(box.get("data-end"))) == bounds
    print("Verified three high-band calls, text label times and both SVG event strips.")


def write_changes(source, stage):
    rate, section = 16384, 4096
    notes = (0, 512, 1536, 2560, 1024, 0)
    samples = []
    for index, hz in enumerate(notes):
        for i in range(section):
            gain = 0.5
            if index == 4 and i >= section - 1024:
                gain *= 0.5 * (1 - math.cos(math.pi * (section - i) / 1024))
            samples.append(round(32768 * gain * math.sin(math.tau * hz * i / rate)))
    with wave.open(str(stage), "wb") as wav:
        wav.setparams((1, 2, rate, len(samples), "NONE", "uncompressed"))
        wav.writeframes(struct.pack(f"<{len(samples)}h", *samples))
    stage.replace(source)


def verify_flux(binary, root):
    """One uninterrupted event with four changing notes."""
    source = root / "changes.wav"
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        write_changes(source, Path(tmp) / "changes.wav")
    flux, onsets, events = [root / f"changes-{kind}.csv" for kind in ("flux", "onsets", "events")]
    subprocess.run([str(binary), str(source), "--fft", "512", "--hop", "64",
                    "--onset-radius", "6", "--onset-db", "-30", "--flux", str(flux),
                    "--onsets", str(onsets), "--events", str(events), "--force", "--quiet"], check=True)

    def read(path):
        with path.open(newline="") as csv_file:
            return list(csv.DictReader(csv_file))

    rows, peaks = read(flux), read(onsets)
    assert len(rows) == 377 and len(peaks) == 4
    event, = read(events)
    assert int(event["active_frames"]) == 260
    assert rows[0]["rise"] == "" and float(rows[1]["rise"]) == 0
    times = []
    for i, (row, hz) in enumerate(zip(peaks, (512, 1536, 2560, 1024)), start=1):
        assert row == rows[int(row["frame"])]
        assert int(row["rise_hz"]) == hz
        times.append(float(row["time_s"]))
        assert abs(times[-1] - .25 * i) <= 64 / 16384
        assert float(event["start_s"]) <= times[-1] < float(event["end_s"])
    print(f"One event, four onsets within one hop of the note changes at {times} s.")


def verify_detected_cues(binary, root):
    clip, table, peaks = (root / name for name in (
        "attack-markers.wav", "attack-markers.csv", "second-attack.csv"))
    args = [binary, root / "changes.wav", "--fft", "512", "--hop", "64",
            "--onset-radius", "6", "--onset-db", "-30", "--embed-cues", "onsets"]
    report = json.loads(subprocess.check_output(args + ["--inspect"]))["audio"]
    subprocess.run(args + ["--audio", clip, "--force", "--quiet"], check=True)
    subprocess.run([binary, clip, "--cues", table, "--force", "--quiet"], check=True)
    subprocess.run([binary, clip, "--start-cue", "2", "--end-cue", "3", "--fft", "4096",
                    "--hop", "4096", "--top", "1", "--peaks", peaks, "--force", "--quiet"], check=True)
    assert report["cue_count"] is None and report["file_bytes"] is None
    assert report["cue_count_upper_bound"] == 54
    assert clip.stat().st_size == 98456 < report["file_bytes_upper_bound"]
    with table.open(newline="") as file:
        coordinates = [(int(r["cue_id"]), int(r["sample"])) for r in csv.DictReader(file)]
    assert coordinates == [(1, 4096), (2, 8128), (3, 12224), (4, 16320)]
    with (root / "changes-onsets.csv").open(newline="") as file:
        assert [int(r["start_sample"]) + 256 for r in csv.DictReader(file)] == [
            sample for _, sample in coordinates]
    with peaks.open(newline="") as file:
        peak, = csv.DictReader(file)
    assert (int(peak["start_sample"]), int(peak["bin"])) == (8128, 384)
    assert float(peak["frequency_hz"]) == 1536 and abs(float(peak["amplitude"]) - .5) < .00002
    print("Verified four onset cues and the 1536 Hz tone between the second and third.")


def verify_cue_charts(binary, root):
    plot, waveform, alignment = (root / name for name in (
        "cue-chart.svg", "cue-wave.svg", "cue-arrival.svg"))
    subprocess.run([binary, root / "cue-notes.wav", "--fft", "1024", "--hop", "128",
                    "--max-hz", "1400", "--plot", plot, "--waveform", waveform,
                    "--mark-cues", "--force", "--quiet"], check=True)
    for image, axis, outside in ((plot, "frames", 2), (waveform, "samples", 0)):
        strip = ET.parse(image).find(".//{*}g[@id='cues']")
        assert strip.get("data-count") == "6" and strip.get("data-axis") == axis
        groups = strip.findall("{*}g[@class='cue']")
        assert [int(g.get("data-count")) for g in groups] == [1, 1, 2, 1, 1]
        assert [int(groups[2].get(k)) for k in ("data-first-id", "data-last-id")] == [15, 90]
        assert sum(int(g.get(k)) for k in ("data-before", "data-after") for g in groups) == outside
    subprocess.run([binary, root / "attack-markers.wav", "--fft", "512", "--hop", "64",
                    "--onset-radius", "6", "--onset-db", "-30", "--mark-events", "--mark-onsets",
                    "--mark-cues", "--plot", alignment, "--force", "--quiet"], check=True)
    svg = ET.parse(alignment)
    assert svg.find(".//{*}g[@id='events']").get("data-count") == "1"
    positions = [[float(g.get("x1")) for g in svg.findall(f".//{{*}}g[@id='{s}']/{{*}}g/{{*}}line")]
                 for s in ("onsets", "cues")]
    assert len(positions[0]) == 4 and positions[0] == positions[1]
    print("Verified cue grouping, both image edges and alignment with four independently redetected onsets.")


def verify_onset_marks(binary, root):
    plot, waveform, labels = [root / p for p in ("attacks.svg", "attacks-wave.svg", "attacks.txt")]
    subprocess.run([str(binary), str(root / "changes.wav"), "--fft", "512", "--hop", "64",
                    "--onset-radius", "6", "--onset-db", "-30", "--mark-events", "--mark-onsets",
                    "--onset-labels", str(labels), "--plot", str(plot), "--waveform", str(waveform),
                    "--force", "--quiet"], check=True)
    with (root / "changes-onsets.csv").open(newline="") as f:
        rows = list(csv.DictReader(f))
    lines = labels.read_text().splitlines()
    assert len(lines) == len(rows) == 4
    for i, (row, line) in enumerate(zip(rows, lines), 1):
        clock = f"{float(row['time_s']):.12f}"
        assert line.split("\t") == [clock, clock, f"Onset {i} ({row['rise_hz']} Hz)"]
    for svg, axis in [(plot, "frames"), (waveform, "samples")]:
        tree = ET.parse(svg)
        assert tree.find(".//*[@id='events']").get("data-count") == "1"
        strip = tree.find(".//*[@id='onsets']")
        assert strip.get("data-axis") == axis and strip.get("data-count") == "4"
        marks = strip.findall(".//*[@class='onset']")
        assert len(marks) == 4
        for mark, row in zip(marks, rows):
            position = int(row["frame"]) if axis == "frames" else int(row["start_sample"]) + 256
            assert int(mark.get("data-peak")) == position
            assert mark.get("data-rise") == row["rise"]
    print("Verified four point labels and both SVG overlays against the onset table.")


def verify_audio(binary, root, source):
    # Audition the first detected event using its exact sample bounds.
    with (root / "high-calls.csv").open(newline="") as file:
        first = next(csv.DictReader(file))
    start = int(first["start_sample"])
    end = int(first["end_sample_exclusive"])
    clip = root / "first-call.wav"
    args = [str(binary), str(source), "--start-sample", str(start), "--end-sample", str(end)]
    plan = json.loads(subprocess.check_output(args + ["--inspect"]))["audio"]
    subprocess.run(args + ["--audio", str(clip), "--force", "--quiet"], check=True)
    assert plan["fits_limits"] and plan["container"] == "RIFF"
    assert plan["file_bytes"] == clip.stat().st_size == 44 + (end - start) * 4
    with wave.open(str(clip), "rb") as exported, wave.open(str(source), "rb") as original:
        assert exported.getnchannels() == 1 and exported.getsampwidth() == 4
        assert exported.getframerate() == RATE and exported.getnframes() == end - start
        original.setpos(start)
        raw = original.readframes(end - start)
        pcm = exported.readframes(end - start)
    assert pcm == b"".join(struct.pack("<i", x << 16) for x, in struct.iter_unpack("<h", raw))
    report = json.loads(subprocess.check_output([str(binary), str(clip), "--inspect"]))
    assert report["input"]["samples_per_channel"] == end - start
    print(f"Compared every sample of the {end - start:,}-sample first call with the source.")


def write_hum(path):
    rate, reference = 16384, 8192
    raw = bytearray()
    for i in range(reference + rate):
        t = i / rate
        value = .125 * math.sin(math.tau * 512 * t)
        if i >= reference:
            value += .375 * math.sin(math.tau * 3072 * t)
        raw.extend(round(value * (1 << 23)).to_bytes(3, "little", signed=True))
    with wave.open(str(path), "wb") as wav:
        wav.setparams((1, 3, rate, 0, "NONE", "uncompressed"))
        wav.writeframes(raw)


def verify_reduction(binary, root):
    source, profile, noisy, reduced = (root / name for name in (
        "hum.wav", "background.csv", "noisy-take.wav", "reduced.wav"))
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        stage = Path(tmp) / "hum.wav"
        write_hum(stage)
        stage.replace(source)
    args = [binary, source, "--fft", "512", "--hop", "128", "--noise-range", "0:8192",
            "--start-sample", "8192", "--reduction-db", "24", "--noise-factor", "1.25"]
    plan = json.loads(subprocess.check_output(args + ["--inspect"]))
    assert plan["noise_reference"]["frames"] == 61 and plan["csv"]["noise_profile_rows"] == 257
    subprocess.run(args + ["--noise-profile", profile, "--band-audio", reduced, "--audio", noisy,
                           "--quiet", "--force"], check=True)
    with profile.open(newline="") as file:
        bins = list(csv.DictReader(file))
    assert len(bins) == 257 and abs(sum(float(b["mean_power"]) for b in bins) - .125 ** 2 / 2) < 2e-8
    clean = [.375 * math.sin(math.tau * 3072 * i / 16384) for i in range(16384)]
    snr, levels = [], []
    for clip in (noisy, reduced):
        peaks = clip.with_suffix(".csv")
        subprocess.run([binary, clip, "--fft", "8192", "--hop", "8192", "--start-sample", "4096",
                        "--end-sample", "12288", "--top", "2", "--peaks", peaks,
                        "--quiet", "--force"], check=True)
        with peaks.open(newline="") as file:
            rows = list(csv.DictReader(file))
        assert [float(r["frequency_hz"]) for r in rows] == [3072, 512]
        assert abs(float(rows[0]["amplitude"]) - .375) < 1e-6
        levels.append(float(rows[1]["dbfs"]))
        with wave.open(str(clip), "rb") as f:
            assert f.getnframes() == 16384 and f.getsampwidth() == 4
            observed = struct.unpack("<16384i", f.readframes(16384))
        error = sum((x / 2**31 - y) ** 2 for x, y in zip(observed, clean))
        snr.append(10 * math.log10(sum(x*x for x in clean) / error))
    assert abs(levels[0] - levels[1] - 24) < .0001
    assert 9.53 < snr[0] < 9.55 and 32.46 < snr[1] < 32.48
    print(f"Verified 24 dB interior hum reduction, full-clip SNR {snr[0]:.2f} to {snr[1]:.2f} dB.")


def verify_comparison(binary, root):
    base = [binary, root / "reduced.wav", "--fft", "1024", "--hop", "256",
            "--start-sample", "1024", "--end-sample", "15360"]
    for hz, name, reference, offset in ((512, "hum", "noisy-take.wav", 0), (3072, "tone", "hum.wav", 8192)):
        args = [*base, "--reference", root / reference, "--min-hz", str(hz - 16), "--max-hz", str(hz + 16)]
        if offset:
            args += ["--reference-start", str(1024 + offset)]
        plan = json.loads(subprocess.check_output([*args, "--inspect"]))
        assert plan["comparison"]["start_sample"] == 1024 + offset
        assert plan["csv"]["comparison_rows"] == 3 and plan["stft"]["frames"] == 53
        table = root / f"{name}-change.csv"
        subprocess.run([*args, "--compare", table, "--force", "--quiet"], check=True)
        with table.open(newline="") as file:
            rows = list(csv.DictReader(file))
        assert [float(r["frequency_hz"]) for r in rows] == [hz - 16, hz, hz + 16]
        for row in rows:
            assert abs(float(row["coherence"]) - 1) < 1e-12
            assert abs(float(row["phase_deg"])) < 1e-6
            assert abs(float(row["change_db"]) - (-24 if hz == 512 else 0)) < 1e-5
        difference = 16 * sum(float(r["difference_psd_per_hz"]) for r in rows)
        expected = (.125 * (1 - 10 ** (-24 / 20))) ** 2 / 2 if hz == 512 else 0
        assert abs(difference - expected) < 1e-8
    print("Compared two time origins over 53 windows. The hum fell 24 dB and the 3072 Hz tone held steady.")


def verify_comparison_audio(binary, root):
    pair, difference, table = (root / name for name in ("before-after.wav", "difference.wav", "difference.csv"))
    treated, original = root / "reduced.wav", root / "noisy-take.wav"
    subprocess.run([binary, treated, "--reference", original, "--start-sample", "4096",
                    "--end-sample", "12288", "--pair-audio", pair, "--difference-audio", difference,
                    "--force", "--quiet"], check=True)

    def pcm(path):
        with wave.open(str(path), "rb") as wav:
            wav.setpos(4096)
            return [word / 2**31 for word in struct.unpack("<8192i", wav.readframes(8192))]

    stereo = list(struct.iter_unpack("<dd", pair.read_bytes()[58:]))
    assert stereo == list(zip(pcm(original), pcm(treated)))
    assert struct.unpack("<8192d", difference.read_bytes()[58:]) == tuple((r-l)/2 for l, r in stereo)
    subprocess.run([binary, difference, "--allow-float", "--fft", "8192", "--hop", "8192",
                    "--top", "1", "--peaks", table, "--force", "--quiet"], check=True)
    with table.open(newline="") as file:
        peak, = csv.DictReader(file)
    assert float(peak["frequency_hz"]) == 512
    assert abs(2 * float(peak["amplitude"]) - .125 * (1 - 10**(-24 / 20))) < 1e-6
    print("Reopened the half-scale difference and identified the 512 Hz change in 8192 pairs.")


def verify_loudness(binary, root):
    report, history = root / "loudness.json", root / "loudness.csv"
    subprocess.run([binary, root / "calls.wav", "--loudness", report,
                    "--loudness-history", history, "--force", "--quiet"], check=True)
    summary = json.loads(report.read_bytes())
    with history.open(newline="") as file:
        rows = list(csv.DictReader(file))
    assert len(rows) == summary["history_rows"] == 64
    assert [r["momentary_lufs"] for r in rows[:3]] == [""] * 3
    assert [r["short_term_lufs"] for r in rows[:29]] == [""] * 29
    for key, count in (("momentary", 61), ("short_term", 35)):
        levels = [float(r[key + "_lufs"]) for r in rows if r[key + "_lufs"]]
        assert len(levels) == summary[key + "_blocks"] == count
        assert max(levels) == summary["max_" + key + "_lufs"]
    assert summary["integrated_blocks"] == 61 and abs(summary["integrated_lufs"] + 6.886071) < 1e-5
    assert rows[-1]["end_sample_exclusive"] == "102400"
    print("Checked 64 timed loudness rows and the integrated result of -6.89 LUFS.")


def verify_mel_image(binary, root):
    png, plot = root / "mel.png", root / "mel.svg"
    subprocess.run([binary, root / "calls.wav", "--fft", "1024", "--hop", "80",
                    "--mel-bands", "80", "--display-floor-db", "-72",
                    "--mel-png", png, "--mel-plot", plot, "--force", "--quiet"], check=True)
    raw = png.read_bytes()
    assert struct.unpack(">II", raw[16:24]) == (1268, 80)
    doc = ET.parse(plot)
    embedded = doc.find(".//{http://www.w3.org/2000/svg}image")
    link = embedded.attrib["{http://www.w3.org/1999/xlink}href"]
    assert base64.b64decode(link.split(",", 1)[1], validate=True) == raw
    ticks = [(int(g.get("data-band")), float(g.get("data-center-hz")))
             for g in doc.iter() if g.get("data-band") is not None]
    assert len(ticks) == 9 and ticks[0][0] == 0 and ticks[-1][0] == 79
    for k, hz in ticks:
        expected = 700 * math.expm1(math.log1p(8000 / 700) * (k + 1) / 81)
        assert math.isclose(hz, expected, rel_tol=1e-12)
    print("Verified all nine Mel axis ticks and identical 1268 by 80 PNG bytes.")


def verify_speech_grid(binary, root):
    archive = root / "speech-grid.npz"
    grid = [binary, root / "calls.wav", "--fft", "512", "--window", "400", "--hop", "160",
            "--mel-bands", "26", "--end-sample", "16000"]
    plan = json.loads(subprocess.check_output([*grid, "--inspect"]))
    assert plan["stft"]["ignored_tail_samples"] == 80
    assert plan["stft"]["zero_padding_per_frame"] == 112
    subprocess.run([*grid, "--features-npz", archive, "--quiet", "--force"], check=True)
    with zipfile.ZipFile(archive) as arrays:
        assert arrays.testzip() is None
        assert struct.unpack("<98Q", arrays.read("start_sample.npy")[128:]) == tuple(range(0, 15521, 160))
        times = struct.unpack("<98d", arrays.read("time_s.npy")[128:])
        assert times[0] == .0125 and times[-1] == .9825
        data = arrays.read("features.npy")
        assert b"(98, 65)" in data[:128] and len(data) == 128 + 98*65*8
        assert all(math.isfinite(x) for x, in struct.iter_unpack("<d", data[128:]))
    timed = root / "ms-grid.npz"
    subprocess.run([binary, root / "calls.wav", "--fft", "auto", "--window-ms", "25",
                    "--hop-ms", "10", "--mel-bands", "26", "--end-s", "1",
                    "--features-npz", timed, "--force", "--quiet"], check=True)
    assert timed.read_bytes() == archive.read_bytes()
    print("Verified 98 frames and byte-identical archives for sample and millisecond controls.")


def verify_mel(binary, root):
    output = root / "mel.csv"
    subprocess.run([binary, root / "calls.wav", "--fft", "1024", "--hop", "512",
                    "--mel-bands", "12", "--end-sample", "8192", "--mel", output,
                    "--force", "--quiet"], check=True)
    with output.open(newline="") as file:
        rows = list(csv.DictReader(file))
    assert len(rows) == 15 * 12
    steady = rows[60:72]
    assert all(int(r["frame"]) == 5 and float(r["time_s"]) == .192 for r in steady)
    assert all(int(r["bins"]) > 0 for r in steady)
    assert sorted(range(12), key=lambda i: -float(steady[i]["power"]))[:4] == [3, 2, 6, 7]
    groups = [sum(float(steady[i]["power"]) for i in pair) for pair in ((2, 3), (6, 7))]
    assert abs(groups[0] - .125) < .00001 and abs(groups[1] - .03125) < .00001
    print(f"Mel filter pairs recover tone powers {groups[0]:.7f} and {groups[1]:.7f}.")
    cepstra = root / "mfcc.csv"
    subprocess.run([binary, root / "calls.wav", "--fft", "1024", "--hop", "512",
                    "--mel-bands", "12", "--end-sample", "8192", "--mfcc", cepstra,
                    "--force", "--quiet"], check=True)
    with cepstra.open(newline="") as file:
        coefficients = list(csv.DictReader(file))
    assert len(coefficients) == 15
    worst = 0
    for index, row in enumerate(coefficients):
        c = [float(row[f"c{k}"]) for k in range(12)]
        for j in range(12):
            ref = rows[12 * index + j]
            assert all(ref[k] == row[k] for k in ("frame", "start_sample", "time_s"))
            log_power = math.log(max(1e-10, float(ref["power"])))
            # Inverse orthonormal cosine transform of the exported values.
            recovered = c[0] / math.sqrt(12) + math.sqrt(2/12) * math.fsum(
                c[k] * math.cos(math.pi * k * (j + .5) / 12) for k in range(1, 12))
            worst = max(worst, abs(recovered - log_power))
    assert worst < 1e-11
    print(f"Recovered all 180 floored Mel log powers from MFCC rows, max error {worst:.3g}.")

    changes = root / "deltas.csv"
    raw = root / "sweep-mfcc.csv"
    bands_file = root / "sweep-mel.csv"
    archive = root / "features.npz"
    subprocess.run([binary, root / "calls.wav", "--fft", "1024", "--hop", "512",
                    "--mel-bands", "12", "--mfcc-count", "6", "--start-sample", "15872",
                    "--end-sample", "24064", "--mfcc", raw, "--mfcc-deltas", changes,
                    "--mel", bands_file, "--features-npz", archive,
                    "--force", "--quiet"], check=True)
    with raw.open(newline="") as file:
        base = list(csv.DictReader(file))
    with changes.open(newline="") as file:
        measured = list(csv.DictReader(file))
    assert len(measured) == len(base) == 15
    assert float(measured[5]["time_s"]) == 1.184

    def regress(values):
        x = [values[0]] * 2 + values + [values[-1]] * 2
        return [math.fsum((j - 2) * x[i+j] for j in range(5)) / 10
                for i in range(len(values))]

    for k in range(6):
        first = regress([float(r[f"c{k}"]) for r in base])
        second = regress(first)
        for i, row in enumerate(measured):
            assert all(row[key] == base[i][key] for key in ("frame", "start_sample", "time_s"))
            assert abs(float(row[f"d{k}"]) - first[i]) < 1e-12
            assert abs(float(row[f"dd{k}"]) - second[i]) < 1e-12
    assert max(abs(float(r["d0"])) for r in measured) > 1
    print("Verified 90 slopes and 90 accelerations across both edges of the selected sweeps.")

    with bands_file.open(newline="") as file:
        bands = [float(r["power"]) for r in csv.DictReader(file)]
    with zipfile.ZipFile(archive) as arrays:
        assert arrays.testzip() is None and len(arrays.namelist()) == 8
        settings = json.loads(arrays.read("metadata.npy")[128:])
        assert settings["column_ranges"]["delta"] == [18, 24]
        assert struct.unpack("<15d", arrays.read("time_s.npy")[128:])[5] == 1.184
        rows = list(struct.iter_unpack("<30d", arrays.read("features.npy")[128:]))
        assert len(rows) == 15
        for i, row in enumerate(rows):
            assert list(row[:12]) == bands[12*i:12*i+12]
            assert list(row[12:18]) == [float(base[i][f"c{k}"]) for k in range(6)]
            assert list(row[18:]) == [float(measured[i][f"{p}{k}"]) for p in ("d", "dd") for k in range(6)]
    print("Matched all 450 feature archive entries to the three CSV exports.")


def verify_normalized(binary, root):
    source, rendered = root / "program.wav", root / "leveled.wav"
    report = root / "leveled.json"
    check, peaks = root / "leveled-check.json", root / "leveled-peaks.csv"
    subprocess.run([binary, source, "--loudness-mode", "program", "--target-lufs", "-4",
                    "--normalized-audio", rendered, "--loudness", report, "--quiet", "--force"],
                   check=True)
    subprocess.run([binary, rendered, "--allow-float", "--loudness-mode", "program",
                    "--loudness", check, "--true-peaks", peaks, "--quiet", "--force"], check=True)
    original = json.loads(report.read_bytes())
    levels = original.pop("normalized_audio")
    assert original == json.loads((root / "capped.json").read_bytes())
    assert (levels["channels"], levels["channel_mask"]) == (6, 0x60f)
    assert abs(levels["integrated_lufs"] + 5.81457) < 1e-5
    assert abs(levels["true_peak_dbtp"] + 1) < 1e-12
    reopened = json.loads(check.read_bytes())
    assert reopened["integrated_lufs"] == levels["integrated_lufs"]
    with peaks.open(newline="") as file:
        rows = list(csv.DictReader(file))
    assert [r["speaker"] for r in rows] == ["FL", "FR", "FC", "LFE", "SL", "SR"]
    assert max(rows, key=lambda r: float(r["true_peak"]))["speaker"] == "LFE"
    assert float(rows[3]["true_peak_dbtp"]) == levels["true_peak_dbtp"]
    print("Reopened the 5.1 normalized WAV, preserving all six speakers at -5.81 LUFS and -1 dBTP.")


def verify_gain(binary, root):
    def plan(source, name, *options):
        target = root / name
        subprocess.run([binary, root / source, "--loudness", target, *options,
                        "--force", "--quiet"], check=True)
        return json.loads(target.read_bytes())["gain_plan"]
    gain = plan("dynamics.wav", "gain.json", "--target-lufs", "-23", "--ceiling-dbtp", "-2")
    capped = plan("program.wav", "capped.json", "--loudness-mode", "program", "--target-lufs", "-4")
    assert not gain["peak_limited"] and gain["estimated_lufs"] == -23
    assert abs(gain["gain_db"] + 6.66002) < 1e-5
    assert capped["peak_limited"] and capped["estimated_peak_dbtp"] == -1
    assert abs(capped["estimated_lufs"] + 5.81457) < 1e-5
    assert capped["gain_linear"] * .5 <= 10 ** (-1 / 20)
    print("Verified an attainable -23 LUFS target and an LFE-constrained 5.1 gain.")


def verify_intersample(binary, root):
    source, table = root / "intersample.wav", root / "true-peaks.csv"
    rate = 48000
    audio = bytearray()
    for i in range(rate):
        fade = gate(i / rate, 1, .025)
        # A 12 kHz sine with peaks halfway between sampling instants.
        # The 1.2 amplitude still produces legal, unclipped PCM16 samples.
        left = 1.2 * math.sin(math.tau * (i % 4 + .5) / 4)
        right = .5 * math.sin(math.tau * (i % 48) / 48)
        audio.extend(struct.pack("<hh", round(32768 * fade * left), round(32768 * fade * right)))
    with wave.open(str(source), "wb") as output:
        output.setparams((2, 2, rate, 0, "NONE", ""))
        output.writeframes(audio)
    subprocess.run([binary, source, "--true-peaks", table, "--force", "--quiet"], check=True)
    with table.open(newline="") as file:
        left, right = list(csv.DictReader(file))
    assert abs(float(left["sample_peak"]) - 1.2 / math.sqrt(2)) < 2e-5
    assert abs(float(left["true_peak"]) - 1.2) < .001
    assert left["true_peak_quarter"] == "2" and left["over_full_scale"] == "1"
    assert float(right["sample_peak"]) == .5 and right["over_full_scale"] == "0"
    print(f"Reconstructed a {float(left['true_peak_dbtp']):+.3f} dBTP intersample peak.")


def verify_range(binary, root):
    # A 1 kHz carrier with two crescendos, a long pause and separate
    # very quiet passages. Each 100 ms period starts at a zero crossing.
    source, report = root / "dynamics.wav", root / "dynamics.json"
    levels = ([None] * 40 + [-48] * 40 +
              [-34 + i / 4 for i in range(100)] + [-9] * 30 +
              [-9 - i / 2 for i in range(40)] + [None] * 50 +
              [-32 + i / 2 for i in range(46)] + [-15] * 34 + [-40] * 20)
    with wave.open(str(source), "wb") as output:
        output.setparams((1, 2, 8000, 0, "NONE", ""))
        for db in levels:
            gain = 0 if db is None else 32767 * 10 ** (db / 20)
            cycle = [round(gain * math.sin(math.tau * i / 8)) for i in range(8)]
            output.writeframesraw(struct.pack("<8h", *cycle) * 100)
    plot = root / "dynamics.svg"
    subprocess.run([binary, source, "--loudness-range", "--loudness", report,
                    "--loudness-plot", plot, "--force", "--quiet"], check=True)
    geometry = {node.get("id"): node for node in ET.parse(plot).iter() if node.get("id")}
    assert "integrated" in geometry and "gate" in geometry
    # The pause splits both series. Its duration differs after averaging.
    for name, count in (("momentary", 314), ("short-term", 340)):
        path = geometry[name].get("d")
        assert path.count("M") == 2 and path.count("L") == count - 2
    stats = json.loads(report.read_bytes())
    span = stats["loudness_range"]
    assert stats["history_rows"] == 400 and span["windows"] == 38
    assert span["windows"] > span["absolute_windows"] > span["gated_windows"] > 0
    assert span["range_lu"] == span["high_lufs"] - span["low_lufs"]
    assert (span["absolute_windows"], span["gated_windows"]) == (33, 28)
    assert abs(span["range_lu"] - 20.67196) < 1e-5
    print(f"Loudness range over {span['gated_windows']} gated windows: {span['range_lu']:.3f} LU.")


def verify_program(binary, root):
    # Front and side pairs each cancel in mono. The separate LFE is
    # intentionally more powerful than either front to test its exclusion.
    source = root / "program.wav"
    rate = 16000
    cycle = bytearray()
    for n in range(rate // 50):
        front = round(8192 * math.sin(math.tau * n / 16))
        side = round(4096 * math.sin(math.tau * n / 32))
        bass = round(16384 * math.sin(math.tau * n / 320))
        cycle.extend(struct.pack("<6h", front, -front, 0, bass, side, -side))
    write_extensible(source, rate, 6, 16, 16, 0x60f, cycle * 160)
    def report(name, *options):
        path = root / (name + ".json")
        subprocess.run([binary, source, *options, "--loudness", path,
                        "--force", "--quiet"], check=True)
        return json.loads(path.read_bytes())
    full = report("program", "--loudness-mode", "program")
    front = report("front", "--loudness-mode", "pair", "--pair", "FL,FR")
    folded = report("folded", "--channel", "mid", "--pair", "FL,FR")
    assert full["channel_weights"] == [1, 1, 1, 0, 1.41, 1.41]
    assert front["channel_weights"] == [1, 1, 0, 0, 0, 0]
    assert folded["integrated_lufs"] is None and folded["absolute_blocks"] == 0
    assert full["integrated_blocks"] == front["integrated_blocks"] == 29
    combined, pair = full["integrated_lufs"], front["integrated_lufs"]
    assert -12 < combined < -10 and -12.2 < pair < -11.9
    print(f"5.1 measures {combined:.3f} LUFS, fronts {pair:.3f} LUFS, mono fronts silent.")


def verify_error_ranges(binary, root):
    audio = root / "alignment.wav"
    table, labels = root / "mismatches.csv", root / "mismatches.txt"
    subprocess.run([binary, audio, "--channel", "2", "--reference", audio, "--reference-channel", "1",
                    "--error-limit", "0.2", "--error-gap", "40", "--error-ranges", table,
                    "--error-labels", labels, "--mark-errors", "--fft", "128", "--hop", "8",
                    "--waveform", root / "differences-wave.svg", "--plot", root / "differences-plot.svg",
                    "--force", "--quiet"], check=True)
    with table.open(newline="") as file:
        rows = list(csv.DictReader(file))
    assert len(rows) == 6 and sum(int(row["exceeded_samples"]) for row in rows) == 51
    assert [int(rows[1][key]) for key in ("start_sample", "end_sample_exclusive",
                                         "span_samples", "exceeded_samples")] == [742, 760, 18, 9]
    assert labels.read_text().splitlines() == [
        f"{row['start_s']}\t{row['end_s']}\tDifference {i}" for i, row in enumerate(rows, 1)]
    for name, axis in (("differences-wave.svg", "samples"), ("differences-plot.svg", "frames")):
        strip = ET.parse(root / name).find(".//{*}g[@id='errors']")
        assert strip.get("data-axis") == axis and strip.get("data-count") == "6"
        rects = strip.findall("{*}rect")
        assert len(rects) == len(rows)
        for rect, row in zip(rects, rows):
            assert rect.get("data-start") == row["start_sample"]
            assert rect.get("data-end") == row["end_sample_exclusive"]
            assert rect.get("data-first-id") == rect.get("data-last-id") == row["range_id"]
    print("Mapped 51 out-of-tolerance samples to six editor ranges on both timelines.")


def verify_error_cues(binary, root):
    audio, track, points = (root / name for name in ("alignment.wav", "marked-errors.wav", "error-points.csv"))
    subprocess.run([binary, audio, "--channel", "2", "--reference", audio, "--reference-channel", "1",
                    "--error-limit", "0.2", "--error-gap", "40", "--embed-cues", "error-peaks",
                    "--difference-audio", track, "--force", "--quiet"], check=True)
    subprocess.run([binary, track, "--allow-float", "--cues", points, "--force", "--quiet"], check=True)
    with (root / "mismatches.csv").open(newline="") as file:
        intervals = list(csv.DictReader(file))
    with points.open(newline="") as file:
        cues = list(csv.DictReader(file))
    assert len(cues) == 6 and cues[1]["sample"] == "745"
    assert [(r["cue_id"], r["sample"]) for r in cues] == [
        (r["range_id"], r["peak_sample"]) for r in intervals]
    print("Reopened all six peak-error cues in the binary64 difference track.")


def verify_error_limit(binary, root):
    args = [binary, root / "reduced.wav", "--reference", root / "noisy-take.wav",
            "--start-sample", "4096", "--end-sample", "12288", "--force", "--quiet"]
    for name, limit, status, count in (("check.json", "0.12", 0, 0),
                                       ("exceeded.json", "0.11", 3, 1536)):
        target = root / name
        result = subprocess.run([*args, "--check-error", limit, "--compare-summary", target],
                                capture_output=True)
        assert result.returncode == status and not result.stdout and not result.stderr
        report = json.loads(target.read_text())
        assert report["samples"] == 8192 and report["changed_samples"] == 7680
        assert report["exceeded_samples"] == count and report["within_limit"] == (status == 0)
        assert report["peak_offset"] == 8 and abs(report["difference_peak"] - .117113) < 1e-6
    subprocess.run([binary, root / "before-after.wav", "--allow-float", "--channel", "1",
                    "--reference", root / "noisy-take.wav", "--reference-start", "4096",
                    "--check-error", "0", "--quiet"], check=True)
    print("Found 1536 samples over 0.11, none over 0.12 and an exact reference-channel copy.")


def verify_reference_file(binary, root):
    reference, result, profile = (root / name for name in (
        "room-tone.wav", "external-reduced.wav", "external-background.csv"))
    subprocess.run([binary, root / "hum.wav", "--end-sample", "8192", "--audio", reference,
                    "--force", "--quiet"], check=True)
    args = [binary, root / "noisy-take.wav", "--fft", "512", "--hop", "128",
            "--noise-file", reference, "--noise-channel", "1",
            "--reduction-db", "24", "--noise-factor", "1.25"]
    ref = json.loads(subprocess.check_output(args + ["--inspect"]))["noise_reference"]
    assert ref["source"] == "external" and ref["sample_rate_hz"] == 16384
    assert ref["channel"] == "1" and ref["frames"] == 61 and ref["end_sample_exclusive"] == 8192
    subprocess.run(args + ["--noise-profile", profile, "--band-audio", result,
                           "--quiet", "--force"], check=True)
    assert profile.read_bytes() == (root / "background.csv").read_bytes()
    assert result.read_bytes() == (root / "reduced.wav").read_bytes()
    print("Verified identical reference levels and 16384 processed samples from a separate room-tone file.")


def write_burst(path):
    samples = []
    for i in range(8192):
        t = i / 16384
        x = .125 * math.sin(math.tau * 512 * t)
        if 3072 <= i < 5120:
            x += .8 * math.sin(math.tau * 3072 * t)
        samples.append(round(x * (1 << 23)) << 8)
    with wave.open(str(path), "wb") as wav:
        wav.setparams((1, 4, 16384, 0, "NONE", "uncompressed"))
        wav.writeframes(struct.pack("<8192i", *samples))


def verify_robust_noise(binary, root):
    source = root / "burst.wav"
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        stage = Path(tmp) / "burst.wav"
        write_burst(stage)
        stage.replace(source)
    wanted = []
    for mode in ("mean", "robust"):
        clip, profile, peaks = (root / f"{mode}-{suffix}" for suffix in (
            "reduced.wav", "noise.csv", "peaks.csv"))
        args = [binary, root / "noisy-take.wav", "--fft", "512", "--hop", "128",
                "--noise-file", source, "--noise-estimator", mode,
                "--reduction-db", "24", "--noise-factor", "1.25"]
        plan = json.loads(subprocess.check_output(args + ["--inspect"]))["noise_reference"]
        assert plan["frames"] == 61
        if mode == "robust":
            assert plan["estimator"] == mode and plan["blocks"] == 31
        subprocess.run(args + ["--noise-profile", profile, "--band-audio", clip,
                               "--force", "--quiet"], check=True)
        subprocess.run([binary, clip, "--fft", "8192", "--hop", "8192", "--start-sample", "4096",
                        "--end-sample", "12288", "--top", "2", "--peaks", peaks,
                        "--force", "--quiet"], check=True)
        with peaks.open(newline="") as file:
            amplitudes = {float(r["frequency_hz"]): float(r["amplitude"]) for r in csv.DictReader(file)}
        assert abs(amplitudes[512] - .125 * 10 ** (-24 / 20)) < 1e-6
        wanted.append(amplitudes[3072])
    assert abs(wanted[0] - .375 * 10 ** (-24 / 20)) < 1e-6
    assert abs(wanted[1] - .375) < 1e-6
    print(f"Verified reference burst effect at 3072 Hz, mean {wanted[0]:.6f}, robust {wanted[1]:.6f}.")


def verify_residual(binary, root):
    retained, removed, report = (root / name for name in ("retained.wav", "removed.wav", "removed.csv"))
    args = [binary, root / "noisy-take.wav", "--noise-file", root / "room-tone.wav",
            "--fft", "512", "--hop", "128", "--noise-factor", "1.25", "--reduction-db", "24"]
    subprocess.run(args + ["--residual-audio", removed, "--band-audio", retained,
                           "--force", "--quiet"], check=True)
    assert retained.read_bytes() == (root / "reduced.wav").read_bytes()
    subprocess.run([binary, removed, "--fft", "8192", "--hop", "8192", "--start-sample", "4096",
                    "--end-sample", "12288", "--top", "1", "--peaks", report,
                    "--force", "--quiet"], check=True)
    with report.open(newline="") as f:
        peak, = csv.DictReader(f)
    assert float(peak["frequency_hz"]) == 512 and abs(float(peak["amplitude"]) - .117113) < 1e-6

    def codes(path):
        with wave.open(str(path), "rb") as wav:
            assert wav.getsampwidth() == 4 and wav.getnframes() == 16384
            return struct.unpack("<16384i", wav.readframes(16384))

    rows = zip(codes(root / "noisy-take.wav"), codes(retained), codes(removed))
    assert all(original == kept + removed_code for original, kept, removed_code in rows)
    print("Recovered all 16384 PCM32 words exactly from the retained and removed tracks.")


def verify_bands(binary, root, source):
    # FFT 1024 at 16 kHz puts bins 95 and 96 at 1484.375 and 1500 Hz.
    args = [str(binary), str(source), "--fft", "1024", "--hop", "256", "--end-s", "1"]
    parts = []
    for bounds, name, keep, reject, height in (
            (["--max-hz", "1484.375"], "low-tone.wav", 750, 2250, .5),
            (["--min-hz", "1500"], "high-tone.wav", 2250, 750, .25)):
        path = root / name
        plan = json.loads(subprocess.check_output(args + bounds + ["--inspect"]))
        assert plan["band_audio"] == {"fits_limits": True, "synthesis_frames": 66}
        summary = subprocess.check_output(args + bounds + ["--band-audio", str(path),
                                                          "--force"], text=True)
        assert "0 clipped samples" in summary
        with wave.open(str(path), "rb") as exported:
            assert exported.getnframes() == RATE and exported.getframerate() == RATE
            values = struct.unpack(f"<{RATE}i", exported.readframes(RATE))
        parts.append(values)

        def amplitude(hz):
            steady = values[1600:14400]
            phase = math.tau * hz / RATE
            c = math.fsum(v * math.cos(i * phase) for i, v in enumerate(steady))
            s = math.fsum(v * math.sin(i * phase) for i, v in enumerate(steady))
            return 2 * math.hypot(c, s) / ((1 << 31) * len(steady))

        assert abs(amplitude(keep) - height) < 1e-5
        assert amplitude(reject) < 1e-7
    with wave.open(str(source), "rb") as original:
        reference = struct.unpack(f"<{RATE}h", original.readframes(RATE))
    error = max(abs(a + b - (r << 16)) for a, b, r in zip(*parts, reference))
    assert error <= 1
    print(f"Recombined two complementary audio bands over 16,000 samples, max error {error} PCM32 codes.")


def verify_octaves(binary, root, source):
    """The 2250 Hz tone puts one Hann neighbor below a band edge."""
    table, psd = root / "thirds.csv", root / "octave-psd.csv"
    command = [str(binary), str(source), "--fft", "1024", "--hop", "80",
               "--start-s", ".15", "--end-s", ".85", "--bands-per-octave", "3"]
    plan = json.loads(subprocess.check_output([*command, "--inspect"]))
    subprocess.run([*command, "--bands", str(table), "--psd", str(psd),
                    "--quiet", "--force"], check=True)
    with table.open(newline="") as file:
        rows = list(csv.DictReader(file))
    with psd.open(newline="") as file:
        powers = [float(r["mean_power"]) for r in csv.DictReader(file)]
    assert len(rows) == plan["csv"]["band_rows"]
    assert len(powers) == sum(int(r["bins"]) for r in rows) == 513
    assert rows[0]["band_index"] == "" and int(rows[0]["first_bin"]) == int(rows[0]["last_bin"]) == 0
    for row in rows:
        start, stop = int(row["first_bin"]), int(row["last_bin"]) + 1
        assert abs(math.fsum(powers[start:stop]) - float(row["mean_power"])) < 1e-14
    bands = {r["band_index"]: float(r["mean_power"]) for r in rows}
    assert abs(bands["-1"] - .125) < .00001
    assert abs(bands["3"] - .03125 / 6) < .00001
    assert abs(bands["4"] - .03125 * 5 / 6) < .00001
    total = math.fsum(bands.values())
    assert abs(total - math.fsum(powers)) < 1e-14
    print(f"Verified 513 PSD bins across {len(rows)} third-octave rows, total power {total:.9f}.")


def verify_band_plot(binary, root, source):
    """Compare the average and strongest frame in each band to the SVG."""
    plot, table = root / "band-chart.svg", root / "band-chart.csv"
    subprocess.run([str(binary), str(source), "--fft", "1024", "--hop", "80",
                    "--bands-per-octave", "6", "--min-hz", "500", "--max-hz", "7000",
                    "--floor-db", "-60", "--band-plot", str(plot), "--bands", str(table),
                    "--quiet", "--force"], check=True)
    with table.open(newline="") as f:
        rows = list(csv.DictReader(f))
    bars = ET.parse(plot).findall(".//{*}g[@class='band']")
    assert len(bars) == len(rows) == 24
    for row, bar in zip(rows, bars):
        assert row["frames"] == "1268"
        assert bar.get("data-index") == row["band_index"]
        for field in ("mean_power", "max_power", "max_frame", "max_time_s", "first_bin", "last_bin"):
            assert bar.get("data-" + field.replace("_", "-")) == row[field]
    average = max(rows, key=lambda r: float(r["mean_power"]))
    strongest = max(rows, key=lambda r: float(r["max_power"]))
    assert abs(float(average["center_hz"]) - 793.7) < .001
    assert strongest["center_hz"] == "4000" and strongest["max_time_s"] == "2.322"
    print("Verified the 24-band chart, including the strongest frame at 4,000 Hz and 2.322 s.")


def verify_psd(binary, root, source):
    table = root / "tone-psd.csv"
    subprocess.run([str(binary), str(source), "--fft", "1024", "--hop", "80", "--start-s", ".15",
                    "--end-s", ".85", "--min-hz", "734.375", "--max-hz", "765.625",
                    "--psd", str(table), "--force"], check=True)
    with table.open(newline="") as file:
        bins = list(csv.DictReader(file))
    assert [int(v["bin"]) for v in bins] == [47, 48, 49]
    assert all(int(v["frames"]) == 128 for v in bins)
    power = math.fsum(float(v["psd_per_hz"]) * float(v["bin_width_hz"]) for v in bins)
    assert abs(power - .5 ** 2 / 2) < 1e-5
    assert math.isclose(power, math.fsum(float(v["mean_power"]) for v in bins), abs_tol=1e-14)
    assert abs(float(bins[1]["max_amplitude"]) - .5) < 1e-5
    print(f"Integrated the 750 Hz tone over three Welch bins and 128 frames: {power:.8f}.")


def write_extensible(source, rate, channels, width, precision, mask, samples):
    stride = channels * (width // 8)
    fmt = struct.pack("<HHIIHHHHI", 0xfffe, channels, rate, rate * stride, stride,
                      width, 22, precision, mask)
    fmt += bytes.fromhex("01000000 0000 1000 8000 00aa00389b71")
    body = b"WAVEfmt " + struct.pack("<I", len(fmt)) + fmt + b"data" + struct.pack("<I", len(samples))
    data = body + samples + (b"\0" if len(samples) & 1 else b"")
    with tempfile.TemporaryDirectory(dir=source.parent) as folder:
        temp = Path(folder) / source.name
        temp.write_bytes(b"RIFF" + struct.pack("<I", len(data)) + data)
        temp.replace(source)


def verify_channel_stats(binary, root):
    rate = 16384
    samples = bytearray()
    for i in range(2048):
        left = round(16384 * math.sin(math.tau * 512 * i / rate))
        right = -left
        if 256 <= i < 264:
            left, right = -32768, 32767
        if 512 <= i < 520:
            left, right = 32767, -32768
        samples.extend(struct.pack("<hhhh", left, right, 4096, 0))
    source, table = root / "soundcheck.wav", root / "channel-stats.csv"
    write_extensible(source, rate, 4, 16, 16, 0xF, samples)
    summary = subprocess.check_output([str(binary), str(source), "--channel-stats", str(table),
                                       "--force"], text=True)
    assert "Samples [0, 2048)" in summary and "frames x" not in summary
    with table.open(newline="") as file:
        rows = list(csv.DictReader(file))
    assert [r["speaker"] for r in rows] == ["FL", "FR", "FC", "LFE"]
    for row, index in zip(rows[:2], [256, 512]):
        assert int(row["peak_sample"]) == index and float(row["peak"]) == 1
        assert all(int(row[k]) == 8 for k in ("negative_rail_samples", "positive_rail_samples",
                                              "longest_rail_run"))
    assert float(rows[2]["dc_offset"]) == .125 and float(rows[2]["ac_rms"]) == 0
    assert int(rows[3]["zero_samples"]) == 2048 and rows[3]["crest_db"] == ""
    assert rows[3]["rms_dbfs"] == "-inf"
    print("Verified eight-sample digital rail runs, constant DC and silence across four channels.")


def verify_surround(binary, root):
    # A four-window 5.1 fixture. The mask uses side speakers, not back speakers.
    rate, size = 16384, 1024
    labels = ["FL", "FR", "FC", "LFE", "SL", "SR"]
    frequencies = [512, 768, 1024, 80, 1280, 1536]
    samples = bytearray()
    for j in range(size * 4):
        for hz in frequencies:
            code = round((1 << 18) * math.sin(math.tau * hz * (j % size) / rate))
            samples.extend((code << 4).to_bytes(3, "little", signed=True))
    source, peaks = root / "surround.wav", root / "surround.csv"
    write_extensible(source, rate, 6, 24, 20, 0x60f, samples)
    info = json.loads(subprocess.check_output([str(binary), str(source), "--inspect"]))["input"]
    assert info["channel_mask"] == 0x60f and info["speakers"] == labels
    assert (info["valid_bits_per_sample"], info["bits_per_sample"]) == (20, 24)
    for label, expected in zip(labels, frequencies):
        subprocess.run([str(binary), str(source), "--channel", label, "--fft", str(size),
                        "--hop", str(size), "--top", "1", "--peaks", str(peaks),
                        "--force", "--quiet"], check=True)
        with peaks.open(newline="") as file:
            rows = list(csv.DictReader(file))
        assert len(rows) == 4
        assert all(float(r["frequency_hz"]) == expected for r in rows)
        assert all(abs(float(r["amplitude"]) - .5) < .000002 for r in rows)
    print("Verified all six named speakers in the 20-in-24-bit surround example.")


def verify_pair(binary, root):
    source = root / "surround.wav"
    args = [str(binary), str(source), "--pair", "SL,SR", "--channel", "side",
            "--fft", "1024", "--hop", "1024", "--top", "2"]
    plan = json.loads(subprocess.check_output([*args, "--inspect"]))
    assert plan["pair"] == {"left": 5, "right": 6}
    assert plan["csv"]["stereo_rows"] == 4 and plan["aligned_audio"]["samples"] == 4096
    peaks, stereo, copy = [root / s for s in ("side-pair.csv", "side-stereo.csv", "sides.wav")]
    subprocess.run([*args, "--peaks", str(peaks), "--stereo", str(stereo),
                    "--aligned-audio", str(copy), "--force", "--quiet"], check=True)
    with stereo.open(newline="") as file:
        rows = list(csv.DictReader(file))
    assert len(rows) == 4 and all(abs(float(r["correlation"])) < 1e-10 for r in rows)
    assert all(abs(float(r["side_fraction"]) - .5) < 1e-10 for r in rows)
    with peaks.open(newline="") as file:
        rows = list(csv.DictReader(file))
    assert len(rows) == 8
    for frame in range(4):
        values = [float(r["frequency_hz"]) for r in rows if int(r["frame"]) == frame]
        assert sorted(values) == [1280, 1536]
    assert all(abs(float(r["amplitude"]) - .25) < .000002 for r in rows)
    with wave.open(str(copy), "rb") as file:
        assert file.getnchannels() == 2 and file.getsampwidth() == 4 and file.getnframes() == 4096
        for j, pair in enumerate(struct.iter_unpack("<ii", file.readframes(4096))):
            expected = tuple(round((1 << 18) * math.sin(math.tau * hz * (j % 1024) / 16384)) << 12
                             for hz in (1280, 1536))
            assert pair == expected
    print("Verified side-speaker routing and all 4,096 extracted SL/SR pairs.")


def main():
    binary = Path(sys.argv[1] if len(sys.argv) > 1 else "./sweepglass").resolve()
    root = Path("demo-output")
    root.mkdir(exist_ok=True)
    source, png, peaks = (root / name for name in ("calls.wav", "calls.png", "peaks.csv"))
    if any(p.is_symlink() for p in (root, source, png, peaks)):
        raise SystemExit("Demo paths must not be symlinks")
    plot = root / "calls.svg"
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        staged = Path(tmp) / "new.wav"
        write_wave(staged)
        staged.replace(source)
    subprocess.run([str(binary), str(source), "--fft", str(FFT), "--hop", str(HOP),
                    "--top", "5", "--floor-db", "-72", "--png", str(png),
                    "--plot", str(plot), "--peaks", str(peaks), "--force"], check=True)
    report = json.loads(subprocess.check_output([str(binary), str(source), "--fft", str(FFT),
                                                 "--hop", str(HOP), "--inspect"]))
    assert report["stft"]["ignored_tail_samples"] == 16
    assert report["csv"]["spectrum_rows"] == 650484
    assert (report["image"]["width"], report["image"]["height"]) == struct.unpack(
        ">II", png.read_bytes()[16:24])
    print("Verified inspection data against the generated image.")
    image = ET.parse(plot).find(".//{http://www.w3.org/2000/svg}image")
    encoded = image.attrib["{http://www.w3.org/1999/xlink}href"].split(",", 1)[1]
    assert base64.b64decode(encoded, validate=True) == png.read_bytes()
    print("Verified the SVG contains the exact same PNG.")
    verify(peaks, png)
    verify_selection(binary, root, source)
    verify_summary(binary, root, source)
    verify_matrices(binary, root, source)
    verify_refinement(binary, root)
    verify_float(binary, root)
    verify_precise_audio(binary, root)
    verify_phase(binary, root)
    verify_reassignment(binary, root)
    verify_peak_selection(binary, root)
    verify_log_plot(binary, root, source)
    verify_reassigned_image(binary, root, source)
    verify_waveform(binary, root, source)
    verify_display_levels(binary, root, source)
    verify_features(binary, root, source)
    verify_tracks(binary, root, source)
    verify_padded_grid(binary, root, source)
    verify_pitch(binary, root)
    verify_cues(binary, root)
    verify_copied_cues(binary, root)
    verify_chroma(binary, root)
    verify_batch(binary, root)
    verify_notes(binary, root)
    verify_midi(binary, root)
    verify_harmonics(binary, root)
    verify_stereo(binary, root)
    verify_coherence(binary, root)
    verify_delay(binary, root)
    verify_sync(binary, root)
    verify_alignment(binary, root)
    verify_rf64(binary, root, source)
    verify_events(binary, root, source)
    verify_flux(binary, root)
    verify_detected_cues(binary, root)
    verify_cue_charts(binary, root)
    verify_onset_marks(binary, root)
    verify_audio(binary, root, source)
    verify_bands(binary, root, source)
    verify_reduction(binary, root)
    verify_comparison(binary, root)
    verify_comparison_audio(binary, root)
    verify_error_limit(binary, root)
    verify_error_ranges(binary, root)
    verify_loudness(binary, root)
    verify_program(binary, root)
    verify_range(binary, root)
    verify_intersample(binary, root)
    verify_gain(binary, root)
    verify_normalized(binary, root)
    verify_speech_grid(binary, root)
    verify_mel(binary, root)
    verify_mel_image(binary, root)
    verify_error_cues(binary, root)
    verify_reference_file(binary, root)
    verify_robust_noise(binary, root)
    verify_residual(binary, root)
    verify_psd(binary, root, source)
    verify_octaves(binary, root, source)
    verify_band_plot(binary, root, source)
    verify_surround(binary, root)
    verify_pair(binary, root)
    verify_channel_stats(binary, root)


if __name__ == "__main__":
    main()
