"""Check the feature NPZ directly against dense NumPy signal processing."""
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


def slopes(x, radius):
    offsets = np.arange(-radius, radius + 1, dtype=np.float64)
    padded = np.pad(x, ((radius, radius), (0, 0)), mode="edge")
    # A covariance divided by the sum of squared offsets is the OLS slope.
    return np.stack([np.correlate(col, offsets) for col in padded.T], axis=1) / (offsets @ offsets)


def compare(binary, folder, pcm, count, m, n, hop, lo, hi, b, c, radius, floor):
    rate = 16000
    start = 137
    target = folder / "features.npz"
    command = [binary, folder / "tones.wav", "--fft", n, "--window", m, "--hop", hop,
               "--start-sample", start, "--end-sample", start + count,
               "--min-hz", lo * rate / n, "--max-hz", hi * rate / n,
               "--mel-bands", b, "--mfcc-count", c, "--mfcc-floor-db", floor,
               "--delta-radius", radius]
    subprocess.run([*map(str, command), "--features-npz", target, "--force", "--quiet"], check=True)
    with np.load(target, allow_pickle=False) as archive:
        settings = json.loads(archive["metadata"].tobytes())
        features = archive["features"]
        x = pcm[start:start + count].astype(np.float64) / 32768
        x = np.pad(x, (0, max(0, m - count)))
        starts = np.arange(0, len(x) - m + 1, hop)
        assert features.shape == (len(starts), b + 3*c)
        assert features.dtype.str == "<f8" and features.flags.c_contiguous
        assert settings["delta_radius"] == radius and settings["mfcc_floor_db"] == floor
        np.testing.assert_array_equal(archive["start_sample"], starts + start)
        np.testing.assert_array_equal(archive["time_s"], (starts + start + m//2) / rate)
        # Independent dense triangular bank, with arbitrary crop boundaries.
        hz = np.fft.rfftfreq(n, 1/rate)[lo:hi+1]
        edge = 700 * np.expm1(np.linspace(*np.log1p(hz[[0, -1]] / 700), b+2))
        edge[0], edge[-1] = hz[0], hz[-1]
        for i, name in enumerate(("lower_hz", "center_hz", "upper_hz")):
            np.testing.assert_allclose(archive[name], edge[i:i+b], rtol=1e-13)
        lo_hz, mid_hz, hi_hz = edge[:-2,None], edge[1:-1,None], edge[2:,None]
        weights = np.maximum(0, np.minimum((hz-lo_hz)/(mid_hz-lo_hz), (hi_hz-hz)/(hi_hz-mid_hz)))
        np.testing.assert_array_equal(archive["bins"], (weights > 0).sum(axis=1))
        w = np.hanning(m+1)[:-1]
        raw = np.fft.rfft(x[starts[:,None] + np.arange(m)] * w, n=n)
        power = np.abs(raw)**2 / (n * np.dot(w, w))
        power[:, 1:-1] *= 2
        mel = power[:, lo:hi+1] @ weights.T
        k = np.arange(c)[:, None]
        basis = np.sqrt(2/b) * np.cos(np.pi / b * k * (np.arange(b) + .5))
        basis[0] /= np.sqrt(2)
        mfcc = np.log(np.maximum(mel, 10**(floor/10))) @ basis.T
        delta = slopes(mfcc, radius)
        dd = slopes(delta, radius)
        errors = []
        for key, expected in (("mel_power", mel), ("mfcc", mfcc), ("delta", delta), ("acceleration", dd)):
            first, end = settings["column_ranges"][key]
            observed = features[:,first:end]
            np.testing.assert_allclose(observed, expected, rtol=1e-10,
                                       atol=2e-15 if key == "mel_power" else 5e-11)
            errors.append(np.max(abs(observed - expected)))
        return features.size, errors


def main():
    binary = Path(sys.argv[1]).resolve()
    rng = np.random.default_rng(701)
    t = np.arange(16384) / 16000
    pcm = np.rint(16384 * np.sin(2*np.pi*(211*t + 1800*t*t)) +
                  2048 * rng.normal(size=len(t))).astype("<i2")
    pcm[137:137+256] = 0
    cases = [
        # count, window, FFT, hop, first/last bin, filters, coefficients, R, floor
        (37, 256, 256, 15, 0, 128, 12, 6, 16, -95),
        (860, 256, 512, 160, 0, 256, 1, 1, 1, -85),
        (3072, 256, 512, 33, 2, 117, 17, 11, 2, -120),
        (13217, 1024, 1024, 80, 0, 512, 40, 13, 2, -100),
        (8492, 1024, 2048, 125, 7, 676, 64, 32, 9, -81.5),
        (5251, 512, 512, 64, 1, 233, 256, 256, 16, -120),
        (4096, 512, 512, 64, 19, 20, 16, 16, 1, -240),
        (16000, 400, 512, 160, 0, 256, 26, 13, 2, -100),
        (8492, 768, 2048, 125, 7, 676, 64, 32, 9, -81.5),
    ]
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        with wave.open(str(folder / "tones.wav"), "wb") as f:
            f.setparams((1, 2, 16000, 0, "NONE", ""))
            f.writeframes(pcm.tobytes())
        results = [compare(binary, folder, pcm, *args) for args in cases]
    print(f"NumPy {np.__version__} checked {sum(n for n, _ in results):,} feature values in {len(cases)} exports.")
    errors = np.max([values for _, values in results], axis=0)
    for name, value in zip(("Mel power", "MFCC", "delta", "acceleration"), errors):
        print(f"Maximum absolute {name} difference {value:.3g}")


if __name__ == "__main__":
    main()
