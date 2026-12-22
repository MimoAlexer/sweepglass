# Mel filter powers

[Worked example](levels-guide.md#compare-mel-filter-powers) · [Options](options.md) · [All exports](exports.md)

Use `--mel FILE` for overlapping band measurements on the same periodic Hann frames as the spectrogram. The default is 40 filters. Use `--mel-bands N` for 1 to 256. Frequency bounds and the FFT grid determine the filter positions. Time selection, channel routing, hop, window length and zero padding follow the ordinary spectrum export.

## Reading a row

| Columns | Meaning |
| --- | --- |
| `frame`, `start_sample`, `time_s` | Zero-based frame index, first sample and window-center time in the source |
| `band` | Zero-based filter index, lowest to highest within each frame |
| `lower_hz`, `center_hz`, `upper_hz` | Triangle vertices at weights 0, 1 and 0 |
| `bins` | Number of FFT centers with strictly positive weight |
| `power` | Weighted sum of one-sided mean-square contributions |
| `rms`, `rms_dbfs` | Square root of power and its level in dBFS, with `-inf` at zero |

Check `--inspect` before writing a large table. The `csv` section gives `mel_rows` and `mel_empty_bands`. Two distinct selected FFT bin centers are required to define the range. If there is only one, both counts are null and a Mel export reports a usage error. With exactly two centers, every triangle is empty because both endpoints carry zero weight.

## Frequency scale

Let L and H be the first and last selected FFT bin frequencies. Set `a = ln(1 + L/700)` and `b = ln(1 + H/700)`. For B filters, the B + 2 vertices from index 0 to B + 1 are

```text
F[i] = 700 × (exp(a + (b − a) × i / (B + 1)) − 1)
```

The vertices have equal spacing on the Mel scale. Each triangle is piecewise linear in **Hz**. Filter j rises from F[j] to F[j + 1] and falls back to zero at F[j + 2]. Each FFT center contributes to at most two filters. The triangles use unit height with no area normalization.

## Power and resolution

For the amplitude A in `--spectrum`, the mean-square bin contribution is `A² × M / (3N)`, where M is the analysis window and N is the FFT size. DC and Nyquist have a factor of two in this convention but lie at zero-weight endpoints if selected. Each output power is the sum of these contributions times the triangle weights. Peak ranking, peak thresholds and display settings have no effect.

Weights sum to one **between the first and last filter centers**. They taper at the outer edges. A sum across all filters can therefore be smaller than the full band power. The [example](../examples/mel.csv) has two tones far from the edges. At 0.192 s the neighboring filters recover 0.1250023 and 0.0312504 mean square.

An empty filter has `bins=0` and stays in the table with a zero power. An occupied but silent filter has a positive bin count and also zero power. For too many empty bands, reduce `--mel-bands` or increase `--fft`. Keeping `--window` fixed while increasing `--fft` samples the same windowed signal more densely. A longer real window can separate closer tones at a cost in time resolution.

## Mel images

The [SVG and PNG example](display-guide.md#draw-a-mel-spectrogram) uses the same `rms_dbfs` values as the CSV. Time increases to the right and the lowest band is at the bottom. Every unpooled row has the same height. The two outer triangle endpoints are outside the displayed center labels.

`--max-width` and `--max-height` pool cells by their largest RMS. The labels continue to indicate the underlying filter centers. The SVG stores each tick's zero-based `data-band` and exact `data-center-hz`. Use `--inspect` to see `mel_image` dimensions, pixel count and whether the result fits. The Mel and ordinary FFT images each have a separate pixel buffer and limit. When exporting both, the display floor, ceiling and size limits are shared.

## Cepstral coefficients

`--mfcc FILE` writes a compact description of each frame. You can request it alone or alongside `--mel`. Both reuse the same filter bank. Each CSV row starts with `frame,start_sample,time_s` and continues with `c0,c1,...`. The default number of coefficients C is the smaller of 13 and B. Set `--mfcc-count` from 1 to B, including c0.

The transform uses the natural logarithm of the Mel **power**. The floor D defaults to −100 dB. Change it with `--mfcc-floor-db` between −240 and 0. This floor affects only the coefficients. Each empty or silent filter receives the floor. The orthonormal DCT-II is

```text
L[j] = ln(max(power[j], 10^(D/10)))
c[0] = sum(L[j]) / sqrt(B)
c[k] = sqrt(2/B) × sum(L[j] × cos(π × (j + 0.5) × k / B)),  1 ≤ k < C
```

All sums use j from 0 through B − 1. A common offset in every log power affects only c0. A constant spectrum, including silence, gives exact zeros for the remaining coefficients. The tool retains c0 as defined above and applies no pre-emphasis, liftering, energy substitution or mean normalization.

With C = B, the inverse transform recovers the **floored log powers**. For the [12-filter example](levels-guide.md#summarize-the-spectral-shape), `make demo` verifies every one of the 180 values against the Mel CSV. Keeping fewer terms reduces detail and file width. For comparison across clips, match the sample rate, analysis window, FFT, frequency bounds, filter count, coefficient count and floor.

## Temporal differences

Use `--mfcc-deltas FILE` to measure how the coefficients change over time. It can run alone or alongside `--mfcc`. The CSV starts with `frame,start_sample,time_s`, then C slopes `d0,...`, then C accelerations `dd0,...`. Each row corresponds to the same frame as the coefficients. The units are change **per hop** and **per hop squared**. For per-second units, multiply the slopes by the sample rate divided by the hop in samples, and the accelerations by the square of that factor.

For each coefficient x and frame t, choose the radius R with `--delta-radius`. It defaults to 2 and accepts 1 through 16. The fit uses a straight line through 2R + 1 neighboring observations.

```text
D(x)[t] = sum(n × (x[t+n] − x[t−n])) / (2 × sum(n²))    for n = 1…R
d = D(c)
dd = D(d)
```

Each pass independently substitutes the nearest available value for out-of-range indexes, including at an explicit selection boundary. At R = 1 the slope is half the difference between the next and previous values. For a ramp `0,1,2,3` the slopes are `0.5,1,1,0.5` and accelerations are `0.25,0.25,−0.25,−0.25`. Endpoint acceleration can therefore reflect padding. A single frame has zero slopes and zero accelerations.

The analysis keeps two short circular buffers. It delays output by 2R frames, then drains the last rows at the end of the selection. Work per frame scales with C × R. Try the [changing tone example](levels-guide.md#follow-changes-in-the-coefficients).

## Feature arrays

`--features-npz FILE` writes a compressed ZIP64 archive of eight NumPy arrays, with no pickled objects or source filenames. The export uses the same transforms and settings as `--mel`, `--mfcc` and `--mfcc-deltas`. It accepts all three sets of controls on its own. The [example](levels-guide.md#save-a-feature-matrix) shows how to access an individual group of columns.

| Array | Type | Meaning |
| --- | --- | --- |
| `features` | little-endian float64 | One row per frame, B + 3C columns |
| `start_sample` | little-endian uint64 | Absolute start of each frame in the original WAV |
| `time_s` | little-endian float64 | Absolute center of each frame in seconds |
| `lower_hz`, `center_hz`, `upper_hz` | little-endian float64 | Three vertices of each Mel filter |
| `bins` | little-endian uint32 | Count of positive-weight bins per filter |
| `metadata` | uint8 | UTF-8 JSON with signal, grid, transforms, dimensions and column ranges |

The first B columns store **linear Mel mean squares**. The next C are MFCCs beginning at c0, then C slopes, then C accelerations. Each entry of `column_ranges` holds a zero-based start and an exclusive end, ready for Python slicing. Use `--inspect` to check `feature_matrix.file_bytes` for the uncompressed `features.npy` member including its 128-byte header. The compressed size depends on the audio and includes axes and archive records.

The writer streams rows in order, retaining at most 2R + 1 frames of Mel powers and coefficients until the difference estimates arrive. NumPy expands a member into memory when you access it. Select a shorter interval to limit memory, or use the three CSV exports for line-by-line processing.

## Checks and cost

The native tests compare sparse weights with dense evaluation. The CLI tests include an independent DFT and an exact case with vertices at 0, 700, 2,100 and 4,900 Hz. A 1,400 Hz cosine of peak amplitude 0.5 splits equally, giving 0.0625 per filter.

Weights and output buffers are allocated once. Each frame requires work proportional to the number of selected bins plus the filter count after the shared FFT. No full time-by-band matrix is kept in memory. MFCC analysis adds a precomputed (C − 1) by B cosine table and O(B × C) arithmetic per frame.
