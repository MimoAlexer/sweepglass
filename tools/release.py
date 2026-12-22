"""Create a deterministic source ZIP and verify only what was packaged."""
import csv
import hashlib
from pathlib import Path
import re
import json
import math
import os
import shlex
import subprocess
import sys
import tempfile
import zipfile
import struct
import zlib
import base64
import xml.etree.ElementTree as ET

MAKE = os.environ.get("SWEEPGLASS_MAKE", "make")
ROOT = Path(__file__).resolve().parents[1]
PATTERNS = ("Makefile", ".gitignore", "*.md", "src/*.cpp", "src/*.hpp", "tests/*.cpp",
            "tests/*.py", "examples/*.py", "examples/*.wav", "examples/*.png",
            "examples/*.json", "examples/*.npy", "examples/*.npz", "examples/*.csv", "examples/*.svg", "examples/*.txt", "examples/*.mid", "tools/*.py",
            "tools/*.java", "docs/*.md")


def sources():
    return sorted({p for pattern in PATTERNS for p in ROOT.glob(pattern)
                   if p.is_file() and not p.is_symlink()})


def pack(path, prefix):
    with zipfile.ZipFile(path, "w") as archive:
        for source in sources():
            name = (Path(prefix) / source.relative_to(ROOT)).as_posix()
            info = zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
            info.external_attr = 0o100644 << 16
            archive.writestr(info, source.read_bytes(), zipfile.ZIP_DEFLATED, compresslevel=9)


def raster(data):
    """Compare the raw scanlines despite possible zlib version differences."""
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("Invalid reference PNG")
    pos = 8
    blocks = []
    while pos < len(data):
        length, kind = struct.unpack_from(">I4s", data, pos)
        end = pos + 8 + length
        if zlib.crc32(data[pos + 4:end]) != struct.unpack_from(">I", data, end)[0]:
            raise ValueError("Bad PNG checksum")
        if kind == b"IDAT":
            blocks.append(data[pos + 8:end])
        pos = end + 4
    return data[16:29], zlib.decompress(b"".join(blocks))


def compare_examples(folder, version):
    for name in ("calls.png", "crossing.png", "calls.svg", "octaves.svg", "trajectory.svg", "marked.svg",
                 "padded.svg", "quiet-before.png", "quiet.png", "quiet.svg", "cue-chart.svg", "cue-arrival.svg",
                 "focused.svg", "focused.png", "differences-plot.svg", "mel.svg", "mel.png", "chroma.svg", "chroma.png"):
        def decode(directory):
            path = folder / directory / name
            if path.suffix == ".svg":
                root = ET.parse(path)
                node = root.find(".//{http://www.w3.org/2000/svg}image")
                href = node.attrib["{http://www.w3.org/1999/xlink}href"]
                png = base64.b64decode(href.split(",", 1)[1], validate=True)
            else:
                png = path.read_bytes()
            if f"Description\0Sweepglass {version} |".encode() not in png:
                raise ValueError(f"Stale example version for {path.name}")
            if name == "marked.svg":
                marks = [p.attrib for p in root.iter() if p.get("data-first-id")]
                if len(marks) != 3:
                    raise ValueError("Expected three marked events")
                return raster(png), marks
            if name in ("trajectory.svg", "padded.svg"):
                paths = [(p.get("data-track-id"), p.get("data-hits"), p.get("d"))
                         for p in root.iter("{http://www.w3.org/2000/svg}path") if p.get("data-track-id")]
                if len(paths) != 2:
                    raise ValueError("Expected two tracks in the example overlay")
                return raster(png), paths
            return raster(png)
        if decode("examples") != decode("demo-output"):
            raise ValueError(f"Bundled image differs from regenerated demo for {name}")


    for directory in ("examples", "demo-output"):
        with zipfile.ZipFile(folder / directory / "session.npz") as arrays:
            if arrays.testzip() or arrays.read("spectrum.npy") != (folder / directory / "phasors.npy").read_bytes():
                raise ValueError("Archive contains a stale or corrupt complex array")
            if directory == "examples":
                axes = {item: arrays.read(item) for item in arrays.namelist() if item != "spectrum.npy"}
            elif axes != {item: arrays.read(item) for item in arrays.namelist() if item != "spectrum.npy"}:
                raise ValueError("Archive axes or metadata differ from the regenerated demo")
    for filename in ("features.npz", "speech-grid.npz"):
        compare_feature_arrays(folder, filename)
    compare_dense_arrays(folder)


def compare_feature_arrays(folder, filename):
    with zipfile.ZipFile(folder / "examples" / filename) as old, \
         zipfile.ZipFile(folder / "demo-output" / filename) as new:
        if old.testzip() or new.testzip() or set(old.namelist()) != set(new.namelist()):
            raise ValueError("Missing or corrupt feature archive member")
        for member in new.namelist():
            a, b = old.read(member), new.read(member)
            if a == b:
                continue
            if a[:128] != b[:128] or len(a) != len(b) or b"'<f8'" not in a[:128]:
                raise ValueError(f"Stale feature archive member {member}")
            for (u,), (v,) in zip(struct.iter_unpack("<d", a[128:]), struct.iter_unpack("<d", b[128:])):
                if not math.isclose(u, v, rel_tol=1e-9, abs_tol=1e-8):
                    raise ValueError(f"Stale array entries in {member}")


def compare_dense_arrays(folder):
    for name, width in (("levels.npy", 8), ("phasors.npy", 16)):
        old = (folder / "examples" / name).read_bytes()
        new = (folder / "demo-output" / name).read_bytes()
        if old[:128] != new[:128] or len(old) != len(new) or len(old) != 128 + 13 * 129 * width:
            raise ValueError(f"Stale matrix header or size for {name}")
        for (a,), (b,) in zip(struct.iter_unpack("<d", old[128:]), struct.iter_unpack("<d", new[128:])):
            if not math.isclose(a, b, rel_tol=1e-10, abs_tol=1e-14):
                raise ValueError(f"Stale matrix entries for {name}")


def verify_document_links(folder):
    """Check local links and heading fragments in the extracted documentation."""
    for source in [*folder.glob("*.md"), *(folder / "docs").glob("*.md")]:
        content = source.read_text(encoding="utf-8")
        for address in re.findall(r"\]\(([^)]+)\)", content):
            if "://" in address or address.startswith("mailto:"):
                continue
            path, _, fragment = address.partition("#")
            target = (source.parent / path).resolve() if path else source.resolve()
            if folder.resolve() not in target.parents or not target.is_file():
                raise ValueError(f"Broken link in {source.name}: {address}")
            if fragment:
                markdown = re.sub(r"```.*?```", "", target.read_text(encoding="utf-8"), flags=re.S)
                headings = re.findall(r"^#{1,6}\s+(.+)$", markdown, re.M)
                slugs = {re.sub(r"[^\w -]", "", h).strip().lower().replace(" ", "-") for h in headings}
                if fragment not in slugs:
                    raise ValueError(f"Missing heading in {source.name}: {address}")


def verify_batch_recipe(folder, parts, stdout):
    if parts[1:3] != ["--batch", "examples"]:
        raise ValueError("Expected a batch on bundled recordings")
    inputs = sorted((folder / "examples").glob("*.wav"))
    if len(inputs) < 2:
        raise ValueError("Expected multiple recordings")
    if "--inspect" in parts or "--summary" in parts:
        data = json.loads(stdout)
        key = "plan" if "--inspect" in parts else "summary"
        if data["exit_code"] or [r["name"] for r in data["files"]] != [p.name for p in inputs]:
            raise ValueError("Unexpected batch document contents")
        for row, path in zip(data["files"], inputs):
            single = subprocess.check_output(["./sweepglass", path, *parts[3:]], cwd=folder)
            if row[key] != json.loads(single):
                raise ValueError(f"Batch {key} differs for {path.name}")
        print(f"Verified {len(inputs)} standalone and batch {key} results")
        return
    if stdout:
        raise ValueError("Unexpected output from a quiet batch")
    position = parts.index("--summary-file")
    pattern = parts[position + 1]
    if pattern != "review-{name}.json":
        raise ValueError(f"Check the batch template: {pattern!r}")
    settings = parts[3:position] + parts[position+2:]
    settings.remove("--quiet")
    report_pos = settings.index("--batch-report")
    report = json.loads((folder / settings[report_pos+1]).read_bytes())
    del settings[report_pos:report_pos+2]
    if (report["exit_code"] or report["counts"]["ok"] != len(inputs)
            or [item["name"] for item in report["files"]] != [f.name for f in inputs]
            or any(item["exit_code"] != 0 or item["status"] != "ok" for item in report["files"])):
        raise ValueError("Unexpected batch status")
    for path in inputs:
        actual = (folder / pattern.format(name=path.name)).read_bytes()
        expected = subprocess.check_output(["./sweepglass", path, *settings, "--summary"], cwd=folder)
        if expected != actual:
            raise ValueError(f"Batch and standalone reports differ for {path.name}")
    print(f"Verified batch reports for {len(inputs)} recordings")


def verify_recipes(folder):
    """Check every command in the quick start and task guides."""
    verify_document_links(folder)
    guides = sorted((folder / "docs").glob("*-guide.md"))
    pages = [folder / "README.md", *guides]
    readme = "\n".join(p.read_text(encoding="utf-8") for p in pages)
    options = (folder / "docs" / "options.md").read_text(encoding="utf-8")
    names = [line.split("|")[1] for line in options.splitlines() if line.startswith("| ")]
    documented = set(re.findall(r"--[a-z][a-z0-9-]*", "\n".join(names)))
    help_page = subprocess.check_output(["./sweepglass", "--help"], cwd=folder, text=True)
    advertised = set(re.findall(r"^  (--[a-z][a-z0-9-]*)\b", help_page, re.M))
    if documented != advertised:
        raise ValueError(f"Option index differs from help: {sorted(documented ^ advertised)}")
    print(f"Verified {len(advertised)} option names against the extracted CLI")
    # The own-audio section uses illustrative file names. Supply real
    # bundled WAVs under those names in the disposable extraction.
    fixtures = {"interview.wav": "balance.wav", "note.wav": "fractional.wav"}
    for name, original in fixtures.items():
        with (folder / name).open("xb") as f:
            f.write((folder / "examples" / original).read_bytes())
    runs = 0
    created_audio = set()
    for block in re.findall(r"```sh\n(.*?)```", readme, re.DOTALL):
        for line in block.replace("\\\n", " ").splitlines():
            parts = shlex.split(line, comments=True)
            if len(parts) < 2 or parts[0] != "./sweepglass":
                continue
            if (not parts[1].startswith("examples/") and parts[1] not in created_audio
                    and parts[1] not in fixtures and parts[1] not in ("--help", "--find", "--batch")):
                raise ValueError(f"Unverified recipe input: {parts[1]}")
            if any(Path(v).is_absolute() or ".." in Path(v).parts for v in parts):
                raise ValueError(f"Expected a local example: {parts!r}")
            result = subprocess.run(parts, cwd=folder, check=True, capture_output=True, text=True)
            if "--batch" in parts:
                verify_batch_recipe(folder, parts, result.stdout)
                runs += 1
                continue
            if "--find" in parts and "--noise-profile" not in result.stdout:
                raise ValueError("Offline option search missed the noise profile")
            if "--help" in parts and "Try this" not in result.stdout:
                raise ValueError("Missing help example")
            if "--summary" in parts:
                summary = json.loads(result.stdout)
                if summary["selection"]["samples"] != summary["selection"]["end_sample_exclusive"] - summary["selection"]["start_sample"]:
                    raise ValueError("Inconsistent summary sample count")
                if parts[1] == "examples/calls.wav" and "--end-s" in parts:
                    expected = (folder / "examples" / "summary.json").read_text()
                    if result.stdout != expected:
                        raise ValueError("Stale summary example")
            if "--inspect" in parts:
                plan = json.loads(result.stdout)
                grid = plan["stft"]
                if plan["csv"]["spectrum_rows"] != grid["frames"] * grid["bins"]:
                    raise ValueError("Example inspection and WAV geometry disagree")
                if parts[1] == "examples/surround.wav" and plan["input"]["speakers"] != [
                        "FL", "FR", "FC", "LFE", "SL", "SR"]:
                    raise ValueError("Unexpected reference speaker mask")
            for flag in ("--summary-file", "--chords", "--chord-labels", "--triads", "--chroma-png", "--chroma-plot", "--chroma", "--features-npz", "--mfcc-deltas", "--mel-png", "--mel-plot", "--mfcc", "--mel", "--normalized-audio", "--true-peaks", "--loudness", "--loudness-history", "--loudness-plot", "--error-ranges", "--error-labels", "--compare-summary", "--pair-audio", "--difference-audio", "--compare-frames", "--compare", "--npz", "--matrix", "--complex-matrix", "--noise-profile", "--cues", "--png", "--plot", "--band-plot", "--peaks", "--tracks", "--pitch", "--notes", "--note-labels", "--midi", "--stereo",
                         "--events", "--flux", "--onsets", "--harmonics", "--features", "--bands", "--psd", "--channel-stats", "--spectrum",
                         "--waveform", "--envelope", "--labels", "--onset-labels", "--audio", "--float-audio", "--band-audio", "--residual-audio", "--coherence", "--delay", "--aligned-audio"):
                if flag in parts and (folder / parts[parts.index(flag) + 1]).stat().st_size == 0:
                    raise ValueError(f"Empty export from {parts!r}")
            for flag in ("--normalized-audio", "--pair-audio", "--difference-audio", "--audio", "--float-audio", "--aligned-audio", "--band-audio", "--residual-audio"):
                if flag in parts:
                    created_audio.add(parts[parts.index(flag) + 1])
            runs += 1
    if runs < 1:
        raise ValueError("No bundled examples found")
    print(f"Verified {runs} README and guide commands against bundled fixtures")


def verify_topic_examples(folder):
    """Execute the single worked command from each CLI help topic."""
    topics = ("input", "display", "tones", "levels", "compare", "stereo", "events", "audio", "files")
    for topic in topics:
        help_page = subprocess.check_output(["./sweepglass", "--help", topic], cwd=folder, text=True)
        command, = [shlex.split(line) for line in help_page.splitlines()
                    if line.startswith("  ./sweepglass examples/")]
        if any(Path(v).is_absolute() or ".." in Path(v).parts for v in command):
            raise ValueError("Expected an example inside the extracted project")
        response = subprocess.run(command, cwd=folder, text=True, capture_output=True, check=True)
        if "--inspect" in command:
            if json.loads(response.stdout)["stft"]["frames"] != 1268:
                raise ValueError("Unexpected frame count in topic example")
            continue
        outputs = [folder / name for name in command if name.startswith("sg-")]
        if not outputs or any(not output.stat().st_size for output in outputs):
            raise ValueError(f"Empty topic output for {topic}")
        for output in outputs:
            if output.suffix == ".csv":
                with output.open(newline="") as file:
                    rows = csv.reader(file)
                    header = next(rows)
                    if len(header) != len(next(rows)):
                        raise ValueError(f"Mismatched CSV columns in {output.name}")
            if output.suffix == ".json":
                stats = json.loads(output.read_text())
                if stats["samples"] != 16384 or stats["changed_samples"] == 0:
                    raise ValueError("Unexpected whole-file comparison")
            if output.suffix == ".svg":
                ET.parse(output)
            if output.suffix == ".wav" and output.read_bytes()[:4] != b"RIFF":
                raise ValueError("Expected a RIFF WAV in the audio recipe")
    print(f"Verified {len(topics)} CLI topic examples")


def verify(path, prefix, directory, version):
    with zipfile.ZipFile(path) as archive:
        if archive.testzip() is not None:
            raise ValueError("Bad ZIP checksum")
        archive.extractall(directory)
    folder = directory / prefix
    if (folder / "build").exists() or (folder / "sweepglass").exists():
        raise ValueError("Archive contains build products")
    subprocess.run([MAKE, "-j2"], cwd=folder, check=True)
    out = subprocess.check_output(["./sweepglass", "--version"], cwd=folder, text=True).strip()
    if out != f"sweepglass {version}":
        raise ValueError("Version mismatch")
    help_text = subprocess.check_output(["./sweepglass", "--help"], cwd=folder, text=True)
    recipe, = [shlex.split(line) for line in help_text.splitlines()
               if line.lstrip().startswith("./sweepglass examples/")]
    if recipe[-1] != "--inspect" or json.loads(subprocess.check_output(recipe, cwd=folder))["stft"]["frames"] != 1268:
        raise ValueError("The help example did not describe the bundled recording")
    verify_topic_examples(folder)
    verify_recipes(folder)
    if not (folder / "calls.png").read_bytes().startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("The quick start did not create a PNG")
    with (folder / "peaks.csv").open(newline="") as file:
        refs = [int(r["bin"]) for r in csv.DictReader(file) if r["frame"] == "64"]
    if refs != [48, 144]:
        raise ValueError("Unexpected reference peaks")
    subprocess.run([MAKE, "test", "demo"], cwd=folder, check=True)
    with (folder / "refined.csv").open(newline="") as file:
        pitch, = csv.DictReader(file)
    if abs(float(pitch["estimated_hz"]) - 997.3) > 0.001:
        raise ValueError("The bundled off-bin reference failed")
    compare_examples(folder, version)
    for name in ("fractional.csv", "notes.csv", "balance.csv", "high-calls.csv", "tone-psd.csv",
                 "channel-stats.csv", "envelope.csv", "coherence.csv", "phase-peaks.csv", "delay.csv", "aligned-delay.csv",
                 "side-pair.csv", "side-stereo.csv", "thirds.csv",
                 "peak-contrast.csv", "peak-spaced.csv", "peak-isolated.csv", "band-chart.csv",
                 "changes-flux.csv", "changes-onsets.csv", "changes-events.csv", "harmonics.csv", "mistuned.csv",
                 "quiet-peaks.csv", "melody-pitch.csv", "melody.csv",
                 "cues.csv", "cue-window.csv", "cue-pitch.csv", "rebased.csv",
                 "attack-markers.csv", "second-attack.csv", "background.csv", "noisy-take.csv", "reduced.csv",
                 "mean-noise.csv", "robust-noise.csv", "mean-peaks.csv", "robust-peaks.csv", "removed.csv",
                 "click-time.csv", "assigned.csv", "float-side.csv", "reopened.csv",
                 "hum-change.csv", "tone-change.csv", "sync.csv", "sync-trimmed.csv", "difference.csv", "mismatches.csv", "error-points.csv", "loudness.csv", "true-peaks.csv", "leveled-peaks.csv", "mel.csv", "mfcc.csv", "deltas.csv", "chroma.csv", "triads.csv", "chords.csv"):
        with (folder / "examples" / name).open(newline="") as a, (folder / "demo-output" / name).open(newline="") as b:
            values_a, values_b = list(csv.reader(a)), list(csv.reader(b))
        if len(values_a) != len(values_b):
            raise ValueError(f"Stale row count in {name}")
        for left, right in zip(values_a, values_b):
            if len(left) != len(right):
                raise ValueError(f"Stale column count in {name}")
            for x, y in zip(left, right):
                if x != y and not math.isclose(float(x), float(y), rel_tol=1e-9, abs_tol=1e-8):
                    raise ValueError(f"Stale example value in {name}")
    for name in ("notes.csv", "note-peaks.csv", "tracks.csv", "crossing.png", "levels.csv",
                 "upper.csv", "balance.csv", "side-peaks.csv", "trajectory.svg", "rf64-peaks.csv", "high-calls.csv", "tone-psd.csv",
                 "surround.csv", "channel-stats.csv", "true-peaks.csv", "waveform.svg", "envelope.csv", "coherence.csv",
                 "marked.svg", "marked-wave.svg", "high-calls.txt", "first-call.wav",
                 "padded.svg", "padded-tracks.csv", "phase-peaks.csv", "delay.csv", "aligned.wav", "aligned-delay.csv",
                 "side-pair.csv", "side-stereo.csv", "sides.wav", "thirds.csv", "octave-psd.csv",
                 "peak-contrast.csv", "peak-spaced.csv", "peak-isolated.csv", "band-chart.csv", "band-chart.svg",
                 "changes-flux.csv", "changes-onsets.csv", "changes-events.csv", "harmonics.csv", "mistuned.csv",
                 "melody-pitch.csv", "melody.csv", "melody.txt", "melody.mid",
                 "cues.csv", "cue-window.csv", "cue-pitch.csv", "cue-note.wav", "marked-note.wav", "rebased.csv",
                 "attack-markers.wav", "attack-markers.csv", "second-attack.csv",
                 "cue-chart.svg", "cue-wave.svg", "cue-arrival.svg",
                 "background.csv", "noisy-take.wav", "reduced.wav", "noisy-take.csv", "reduced.csv",
                 "room-tone.wav", "external-reduced.wav", "external-background.csv",
                 "mean-reduced.wav", "robust-reduced.wav", "mean-noise.csv", "robust-noise.csv",
                 "mean-peaks.csv", "robust-peaks.csv", "removed.csv", "removed.wav", "retained.wav",
                 "click-time.csv", "assigned.csv", "float-side.csv", "float-side.wav",
                 "reopened.csv", "precise-side.wav", "hum-change.csv", "tone-change.csv", "sync.csv", "sync-trimmed.csv",
                 "before-after.wav", "difference.wav", "difference.csv", "check.json", "mismatches.csv", "mismatches.txt",
                 "differences-plot.svg", "differences-wave.svg", "marked-errors.wav", "error-points.csv", "loudness.json", "loudness.csv",
                 "program.json", "front.json", "folded.json", "dynamics.json", "dynamics.svg", "gain.json", "capped.json",
                 "leveled.wav", "leveled.json", "leveled-check.json", "leveled-peaks.csv", "mel.csv", "mfcc.csv", "deltas.csv", "chroma.csv", "triads.csv", "chords.csv", "chords.txt", "speech-grid.npz", "ms-grid.npz", "summary.json", "features.npz", "mel.png", "mel.svg", "chroma.png", "chroma.svg",
                 "quiet.wav", "quiet-peaks.csv", "quiet-before.csv", "quiet-before.png", "quiet.png", "quiet.svg",
                 "attacks.svg", "attacks-wave.svg", "attacks.txt", "focused.svg", "focused.png",
                 "low-tone.wav", "high-tone.wav"):
        if (folder / name).read_bytes() != (folder / "demo-output" / name).read_bytes():
            raise ValueError(f"Recipe and demo outputs disagree on {name}")
    for name in ("summary.json", "batch.json", "grid.json", "check.json", "loudness.json", "program.json", "front.json", "folded.json", "dynamics.json", "dynamics.svg", "gain.json", "capped.json", "leveled.wav", "leveled.json", "leveled-check.json", "mismatches.txt", "differences-wave.svg", "marked-errors.wav", "before-after.wav", "difference.wav", "precise-side.wav", "float-side.wav", "removed.wav", "mean-reduced.wav", "robust-reduced.wav", "room-tone.wav", "noisy-take.wav", "reduced.wav", "cue-wave.svg", "attack-markers.wav", "marked-note.wav", "cue-note.wav", "melody.mid", "melody.txt", "chords.txt", "attacks.svg", "attacks-wave.svg", "attacks.txt",
                 "sides.wav", "aligned.wav", "band-chart.svg", "waveform.svg", "marked-wave.svg", "high-calls.txt", "first-call.wav",
                 "low-tone.wav", "high-tone.wav"):
        target = folder / "demo-output" / name if name in ("summary.json", "batch.json", "grid.json") else folder / name
        if (folder / "examples" / name).read_bytes() != target.read_bytes():
            raise ValueError(f"Stale example for {name}")
    for name in ("calls.wav", "fractional.wav", "notes.wav", "balance.wav", "field.wav", "surround.wav", "program.wav", "dynamics.wav", "intersample.wav",
                 "soundcheck.wav", "phase.wav", "alignment.wav", "changes.wav", "distortion.wav", "chords.wav", "melody.wav", "cue-notes.wav", "hum.wav", "burst.wav", "click.wav", "floating.wav"):
        if (folder / "examples" / name).read_bytes() != (folder / "demo-output" / name).read_bytes():
            raise ValueError(f"Bundled and regenerated audio differ for {name}")
    for name in ("calls.png", "calls.svg", "peaks.csv", "levels.npy", "phasors.npy", "session.npz"):
        if (folder / name).read_bytes() != (folder / "demo-output" / name).read_bytes():
            raise ValueError(f"Bundled and regenerated examples disagree on {name}")


def main():
    header = (ROOT / "src/options.hpp").read_text(encoding="utf-8")
    version = re.search(r'version\[\] = "(\d+\.\d+\.\d+)"', header).group(1)
    prefix = "sweepglass-" + version
    target = ROOT / "dist"
    target.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target, prefix="test extraction ") as tmp:
        location = Path(tmp)
        path = location / (prefix + "-source.zip")
        pack(path, prefix)
        verify(path, prefix, location, version)
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        destination = target / path.name
        if destination.exists() and destination.read_bytes() != path.read_bytes():
            sys.exit("A different release already uses that version. Increment the version first.")
        if not destination.exists():
            path.replace(destination)
        print(f"Verified {destination.name} ({destination.stat().st_size} bytes)")
        print(f"SHA-256 {digest}")


if __name__ == "__main__":
    main()
