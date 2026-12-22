"""Compare Sweepglass NPY matrices with NumPy rfft and irfft on local WAVs."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import wave

try:
    import numpy as np
except ImportError:
    raise SystemExit("This optional check needs a locally installed NumPy.")


def check(binary, fixture, folder, begin, end, m, n, hop, lo, hi):
    command = [binary, fixture, "--start-sample", begin, "--end-sample", end, "--window", m,
               "--fft", n, "--hop", hop, "--min-hz", lo, "--max-hz", hi]
    command = list(map(str, command))
    plan = json.loads(subprocess.check_output([*command, "--inspect"], cwd=folder))
    subprocess.run([*command, "--matrix", "a.npy", "--complex-matrix", "z.npy", "--npz", "session.npz", "--force", "--quiet"],
                   cwd=folder, check=True)
    a, z = (np.load(folder / name, mmap_mode="r", allow_pickle=False) for name in ("a.npy", "z.npy"))
    with wave.open(str(fixture), "rb") as wav:
        assert wav.getsampwidth() == 2 and wav.getnchannels() == 1
        rate = wav.getframerate()
        wav.setpos(begin)
        x = np.frombuffer(wav.readframes(end - begin), dtype="<i2") / 32768.0
    if len(x) < m:
        x = np.pad(x, (0, m - len(x)))
    starts = np.arange(0, len(x) - m + 1, hop)
    frames = x[starts[:, None] + np.arange(m)]
    windowed = frames * np.hanning(m + 1)[:-1]
    scale = np.full(n // 2 + 1, 4.0 / m)
    scale[[0, -1]] *= .5
    hz = np.fft.rfftfreq(n, 1.0 / rate)
    crop = (hz >= lo) & (hz <= hi)
    expected = np.fft.rfft(windowed, n=n)[:, crop] * scale[crop]
    assert a.shape == z.shape == expected.shape
    assert a.dtype.str == "<f8" and z.dtype.str == "<c16"
    assert a.flags.c_contiguous and z.flags.c_contiguous
    for key, target in (("amplitude", "a.npy"), ("complex", "z.npy")):
        assert (folder / target).stat().st_size == plan["matrices"][key]["file_bytes"]
    with np.load(folder / "session.npz", allow_pickle=False) as archive:
        meta = json.loads(archive["metadata"].tobytes())
        assert meta["sample_rate_hz"] == rate and meta["window_samples"] == m
        np.testing.assert_array_equal(archive["spectrum"], z)
        np.testing.assert_array_equal(archive["start_sample"], starts + begin)
        np.testing.assert_array_equal(archive["time_s"], (starts + begin + m // 2) / rate)
        np.testing.assert_array_equal(archive["bin"], np.flatnonzero(crop))
        np.testing.assert_array_equal(archive["frequency_hz"], hz[crop])
    np.testing.assert_allclose(a, np.abs(expected), rtol=0, atol=2e-14)
    np.testing.assert_allclose(z, expected, rtol=0, atol=2e-14)
    reverse_error = 0.0
    if np.all(crop):
        recovered = np.fft.irfft(z / scale, n=n)
        truth = np.pad(windowed, ((0, 0), (0, n - m)))
        np.testing.assert_allclose(recovered, truth, rtol=0, atol=2e-14)
        reverse_error = np.max(np.abs(recovered - truth))
    return z.size, np.max(np.abs(a - np.abs(expected))), np.max(np.abs(z - expected)), reverse_error


def main():
    binary = Path(sys.argv[1] if len(sys.argv) > 1 else "./sweepglass").resolve()
    calls = Path(__file__).resolve().parents[1] / "examples" / "calls.wav"
    settings = [
        (0, 102400, 1024, 1024, 80, 0, 8000),
        (5120, 7104, 1024, 1024, 80, 500, 2500),
        (16837, 51234, 256, 2048, 83, 0, 8000),
        (17122, 21999, 128, 512, 15, 512, 3793),
        (78500, 78517, 1024, 4096, 51, 0, 8000),
        (112, 81775, 65536, 65536, 16384, 0, 8000),
        (7419, 11637, 16, 16, 5, 8000, 8000),
        (0, 16000, 400, 512, 160, 0, 8000),
        (131, 11703, 480, 512, 87, 0, 8000),
        (777, 9470, 1102, 2048, 371, 0, 8000),
        (555, 3555, 18, 32, 7, 0, 8000),
        (0, 65534, 65534, 65536, 32767, 0, 8000),
    ]
    with tempfile.TemporaryDirectory(prefix="matrix check ") as temp:
        measurements = [check(binary, calls, Path(temp), *case) for case in settings]
    values = sum(row[0] for row in measurements)
    a, z, reconstructed = (max(row[i] for row in measurements) for i in (1, 2, 3))
    print(f"NumPy {np.__version__} checked {values:,} bins in {len(settings)} grids. "
          f"Maximum error | amplitude {a:.3g} | complex {z:.3g} | inverse {reconstructed:.3g}")


if __name__ == "__main__":
    main()
