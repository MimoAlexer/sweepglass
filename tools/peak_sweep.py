"""Check the four-times interpolator against exact samples of a continuous sine."""
import csv
import math
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import wave

RATE, AMPLITUDE, PHASES = 48000, .75, 32
FREQUENCIES = (1000, 4000, 6000, 9000, 12000, 15000, 16000, 18000, 20000, 21000, 22000, 23000)


def analytic(hz, phase, factor):
    # There is at least one full period on the flat section at both rates.
    rate = RATE * factor
    period = rate // math.gcd(rate, hz)
    return AMPLITUDE * max(abs(math.sin(math.tau * hz * i / rate + phase)) for i in range(period))


def run(binary, folder, hz):
    path, target = folder / "sines.wav", folder / "peaks.csv"
    angles = [i * math.pi / PHASES for i in range(PHASES)]
    data = bytearray()
    size = 2400
    for i in range(size):
        fade = math.sin(math.pi / 2 * min(1, i / 480, (size - 1 - i) / 480)) ** 2
        code = (1 << 31) * AMPLITUDE * fade
        angle = math.tau * hz * i / RATE
        data.extend(struct.pack(f"<{PHASES}i", *(round(code * math.sin(angle + p)) for p in angles)))
    with wave.open(str(path), "wb") as writer:
        writer.setparams((PHASES, 4, RATE, 0, "NONE", ""))
        writer.writeframes(data)
    subprocess.run([binary, path, "--true-peaks", target, "--force", "--quiet"], check=True, timeout=30)
    with target.open(newline="") as file:
        rows = list(csv.DictReader(file))
    if len(rows) != len(angles):
        raise ValueError("Incomplete peak table")
    errors = []
    for phase, row in zip(angles, rows):
        sample, peak = float(row["sample_peak"]), float(row["true_peak"])
        ideal = analytic(hz, phase, 4)
        if abs(sample - analytic(hz, phase, 1)) > 3e-10 or not sample <= peak <= 1.01:
            raise ValueError(f"Unexpected peak at {hz} Hz, {phase} radians")
        errors.append((20 * math.log10(sample / AMPLITUDE), 20 * math.log10(peak / AMPLITUDE),
                       20 * math.log10(peak / ideal)))
    return tuple(max(abs(x) for x in column) for column in zip(*errors))


def main():
    binary = Path(sys.argv[1] if len(sys.argv) > 1 else "./sweepglass").resolve()
    print("Worst absolute errors in dB across 32 phases at 48000 Hz")
    print("    Hz    samples vs sine    estimate vs sine    estimate vs ideal 4x grid")
    with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent) as tmp:
        for hz in FREQUENCIES:
            original, continuous, grid = run(binary, Path(tmp), hz)
            print(f"{hz:6} {original:18.6f} {continuous:19.6f} {grid:28.6f}")
            if hz <= 18000 and grid > .01:
                raise ValueError(f"Unexpected interpolation error at {hz} Hz")
    print(f"Verified {len(FREQUENCIES) * PHASES} PCM32 sine channels.")


if __name__ == "__main__":
    main()
