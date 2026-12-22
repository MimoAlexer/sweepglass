"""Measure trajectory retention on the bundled two-chirp recording."""
import argparse
import csv
import itertools
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
RATE = 16000
LENGTH = 35200  # samples in [1.15, 3.35)


def references(t):
    return (600 + 2640 * (t - 1.05), 6500 - 2000 * (t - 1.05))


def score(table, size, hop, fft):
    """A single identity must explain each chirp throughout separated regions."""
    observed = {}
    with table.open(newline="") as file:
        for row in csv.DictReader(file):
            observed.setdefault(int(row["frame"]), {})[int(row["track_id"])] = float(row["track_hz"])
    count = 1 + (LENGTH - size) // hop
    df = RATE / fft
    # Treat the crossing itself as ambiguous. Require at least four bins of
    # separation and at least the sum of the two full-window frequency sweeps.
    separation = max(4 * RATE / size, (2640 + 2000) * size / RATE)
    truth = {}
    for frame in range(count):
        t = 1.15 + (size / 2 + frame * hop) / RATE
        up, down = references(t)
        if abs(up - down) >= separation:
            truth[frame] = (up, down)
    if len(observed.get(0, {})) != 2:
        return 0.0
    ids = sorted(observed[0], key=observed[0].get)  # rising starts lower

    def matches(frame, path):
        measured = observed.get(frame, {}).get(ids[path])
        return measured is not None and abs(measured - truth[frame][path]) <= df

    if not all(matches(j, path) for j in (0, count - 1) for path in (0, 1)):
        return 0.0
    return min(sum(matches(j, path) for j in truth) / len(truth) for path in (0, 1))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", nargs="?", type=Path, default=ROOT / "sweepglass")
    parser.add_argument("--csv", action="store_true", help="write individual scores to stdout")
    parser.add_argument("--pad-to", type=int, choices=(2048, 4096, 8192),
                        help="hold the transform size constant while varying Hann duration")
    args = parser.parse_args()
    binary = args.command.resolve()
    report = csv.writer(sys.stdout)
    if args.csv:
        report.writerow(["fft", "window", "hop", "floor_db", "step_bins", "coverage", "retained"])
    with tempfile.TemporaryDirectory() as tmp:
        target = Path(tmp) / "tracks.csv"
        for size in (256, 512, 1024, 2048):
            scores = []
            fft = args.pad_to or size
            for hop, floor, step in itertools.product((64, 80, 128, 160, 256),
                                                       (-16, -20, -35), (1.5, 2, 3, 4)):
                cmd = [str(binary), str(ROOT / "examples/calls.wav"), "--start-s", "1.15",
                       "--end-s", "3.35", "--top", "2", "--track-gap", "8", "--fft", str(fft),
                       "--window", str(size),
                       "--hop", str(hop), "--floor-db", str(floor), "--track-step", str(step),
                       "--tracks", str(target), "--force", "--quiet"]
                subprocess.run(cmd, check=True, timeout=30)
                coverage = score(target, size, hop, fft)
                scores.append(coverage)
                if args.csv:
                    report.writerow([fft, size, hop, floor, step, f"{coverage:.8f}", int(coverage >= .95)])
            if not args.csv:
                retained = sum(v >= .95 for v in scores)
                print(f"FFT {fft:4d}, window {size:4d}   {retained:2d}/{len(scores)} runs retained both IDs")


if __name__ == "__main__":
    main()
