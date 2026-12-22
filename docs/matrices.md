# Spectral matrices

`--matrix` saves the same linear amplitudes as `--spectrum`. `--complex-matrix` retains the phase as well. Both are uncompressed NPY 1.0 files. You can read a few rows from a large file without loading the whole array. The CLI has no dependency on Python or NumPy.

| Flag | NPY type | Each cell | File bytes |
| --- | --- | --- | ---: |
| `--matrix` | `<f8` | One little-endian binary64 amplitude | `128 + 8 × frames × bins` |
| `--complex-matrix` | `<c16` | Real and imaginary binary64 components in that order | `128 + 16 × frames × bins` |

## Reading the axes

Rows are analysis frames in time order. Columns are the selected bins, lowest frequency first. Both dimensions remain present even for a single frame or bin. NPY records the array shape, type and storage order. Save the corresponding [inspection JSON](../examples/grid.json) alongside it to preserve the sample rate and coordinates. The [example amplitude](../examples/levels.npy) and [complex array](../examples/phasors.npy) were made with FFT 1024, hop 80, samples 5,120 through 7,103, and bins 32 through 160 of the [main fixture](../examples/calls.wav).

```sh
./sweepglass examples/calls.wav --fft 1024 --hop 80 --start-sample 5120 \
  --end-sample 7104 --min-hz 500 --max-hz 2500 --inspect > grid.json
```

From the project root, an optional Python session with NumPy can read the bundled files as follows.

```python
import json
from pathlib import Path
import numpy as np

plan = json.loads(Path("examples/grid.json").read_text())
grid = plan["stft"]
selection = plan["selection"]
rate = plan["input"]["sample_rate_hz"]
a = np.load("examples/levels.npy", mmap_mode="r", allow_pickle=False)
z = np.load("examples/phasors.npy", mmap_mode="r", allow_pickle=False)
assert a.shape == z.shape == (grid["frames"], grid["bins"])
assert a.shape == (13, 129)

seconds = (selection["start_sample"] + np.arange(a.shape[0]) * grid["hop"]
           + grid["window_samples"] / 2) / rate
hz = (selection["first_bin"] + np.arange(a.shape[1])) * grid["bin_hz"]
i = int(a[0].argmax())
print(seconds[0], hz[i], a[0, i])  # 0.352 750.0 0.5000046306405959
np.testing.assert_allclose(np.abs(z), a, rtol=0, atol=2e-15)
```

For a large matrix, apply whole-array operations like `abs` only to the rows you need. The data is in C order with a fixed 128-byte header. To read a single element without NumPy, seek to `128 + (frame * bins + column) * cell_bytes`. Unpack one or two little-endian doubles. The `matrices` section of `--inspect` gives both byte totals. A null total means a file would exceed the signed 64-bit size limit. Check available disk space separately.

## Compressed dataset

Use `--npz` to store a complete spectral dataset. The [example](../examples/session.npz) covers the same 13 frames as the two standalone matrices. It uses a ZIP64 container with six DEFLATE-compressed NPY arrays and no object arrays or pickled values.

| Key in `numpy.load` | Type | Shape | Meaning |
| --- | --- | --- | --- |
| `spectrum` | `<c16` | frames × bins | Exact uncompressed contents of `--complex-matrix` |
| `start_sample` | `<u8` | frames | Absolute frame start indices in the original WAV |
| `time_s` | `<f8` | frames | Absolute seconds at the nominal center of each window |
| `bin` | `<u4` | bins | Original bin numbers, increasing from the selected first bin |
| `frequency_hz` | `<f8` | bins | Bin centers in Hz |
| `metadata` | `\|u1` | bytes | UTF-8 JSON, recoverable via `json.loads(recording["metadata"].tobytes())` |

The settings include the program version, selected signal, sample rate, periodic Hann window, lengths, hop, source interval, bin limits, shape and normalization. The time origin stays with the input WAV. Use the integer sample axis when precision is important. A short padded clip may have a nominal center beyond its last real sample.

The native writer appends a single complex row at a time and generates the axis vectors in blocks. It can also write a standalone complex matrix from the same encoded row. The compressed size depends on the signal. `--inspect` reports the exact uncompressed spectrum size in `matrices.complex.file_bytes`. The time axes use 16 additional bytes per frame, the frequency axes use 12 per bin, plus array headers, JSON and ZIP records. A dense noisy signal may compress very little.

When NumPy reads a key from the compressed archive it materializes that whole array. For selective access, open the file with `zipfile.ZipFile`, copy just `spectrum.npy` to a new local file, and use `numpy.load` with `mmap_mode="r"` and `allow_pickle=False`. Loading the coordinate vectors alone does not decompress the spectrum.

## Scaling and reconstruction

Let `M` be the periodic Hann length and `N` the transform length. A normalized coefficient uses `2/M` times the raw negative-exponent DFT at DC and Nyquist and `4/M` at each interior bin. Its modulus agrees with the corresponding linear amplitude up to floating-point rounding. `angle(z)` follows the same phase convention as [the CSV](phase.md), with no meaningful phase at zero. The threshold, logarithmic display, image pooling, reassignment and peak-selection settings do not filter the arrays.

For a **full frequency range** only, undo that scale before an inverse real FFT. The result is the windowed frame, followed by any FFT padding.

```python
# z_full has all bins, including DC and Nyquist.
row = z_full[0].copy()
row *= window_samples / 4
row[[0, -1]] *= 2
windowed = np.fft.irfft(row, n=fft)
```

A crop omits coefficients and a magnitude-only matrix omits phase. Neither can uniquely recover the waveform. The [band reconstruction guide](reconstruction.md) explains how overlapping frames form continuous audio with a synthesis window and boundary handling.

## Verification and cost

`make matrix-interop` uses an existing local NumPy installation. In twelve grids with 1,263,040 cells, NumPy 2.3.5 measured maximum absolute errors of 3.33 × 10⁻¹⁶ for amplitudes, 3.89 × 10⁻¹⁶ for complex numbers and 8.60 × 10⁻¹⁶ for inverse transforms. The ordinary `make test` checks the NPY syntax, direct DFT and inverse sums using only the standard library.

`make matrix-bench` alternates three whole CLI invocations on the first 1.25 seconds of the demo, 238 frames by 513 bins. Each process reads the WAV and writes a fresh file. The following measurements used v1.50, GCC 14.2 at `-O3`, on a shared Linux x86-64 machine. Each median uses seven timed trials after a warm-up.

| Export | File size | Median | Range |
| --- | ---: | ---: | ---: |
| Full spectrum CSV | 7,756,926 bytes | 84.70 ms | 73.17–106.36 ms |
| Amplitude NPY | 976,880 bytes | 12.79 ms | 10.35–30.08 ms |
| Complex NPY | 1,953,632 bytes | 16.56 ms | 8.95–33.33 ms |

A CSV repeats metadata and also contains dBFS. The array carries only the specified values. Timing varies with machine load, file storage and recording size. The writer keeps one reusable row buffer, at most 524,304 bytes for a full-width complex row.
