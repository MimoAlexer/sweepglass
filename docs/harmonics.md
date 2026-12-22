# Measuring harmonic distortion at a known frequency

Start with the [997.3 Hz example](music-guide.md#measure-harmonic-distortion). A known generator setting is useful because the harmonics are tied to it. If the actual frequency may have drifted, first check a long, steady section with [phase measurements](phase.md). A short excerpt of music or speech rarely has constant harmonic frequencies throughout each window.

## Choose the window and orders

For sample rate R, window length M and highest requested order H, the fundamental F in hertz must satisfy both inequalities.

```text
F      ≥ 2 R / M
H × F  ≤ R / 2 − R / M
```

Allow at least two cycles of the fundamental and leave at least one window-frequency interval below Nyquist for the last order. Increasing M can help with low tones. Reducing H can help with high ones. With R = 48,000 Hz and M = 4,096 the spacing R/M is 11.71875 Hz. Five orders fit for fundamentals from 23.4375 through 4,797.65625 Hz.

`--harmonic-count` includes order 1. Choose 2 to 16, with 5 as the default. Pass `--fundamental-hz` to `--inspect` to validate the grid and see `csv.harmonic_rows`. The value is null when no fundamental was supplied.

## What the fit measures

Within each complete window Sweepglass fits the following model directly to the selected PCM channel, mix, mid or side. The time origin is at the center of the sample grid, halfway between the two central samples.

```text
t = (i − (M − 1)/2) / R
x[i] ≈ c + sum(a[h] cos(2π h F t) + b[h] sin(2π h F t)), h = 1 ... H
A[h] = hypot(a[h], b[h])
THD = sqrt(sum(A[h]² for h = 2 ... H)) / A[1]
```

Every sample has equal weight. The fitted offset and all harmonic pairs are solved together by least squares. This allows noninteger cycles and separates neighboring basis components even when they are not orthogonal. Pairing samples at opposite offsets from the center separates an even system (cosines and DC) from an odd system (sines). The program factors the two systems once and reuses them. It evaluates the fitted waveform to measure the remaining RMS error directly.

The analysis follows the same start samples, window length and hop as the STFT. It uses the full time-domain signal. Hann weighting, FFT zero padding, `--min-hz`, `--max-hz`, peak selection and image limits do not change a fit. A changed `--fft` can change the default `--window`, so specify both when comparing settings.

## Reading the CSV

There are H rows per frame in increasing harmonic order. The last four fields repeat frame-level measurements.

| Columns | Meaning |
| --- | --- |
| `frame`, `start_sample`, `time_s`, `valid_samples` | Frame index from zero, original start sample, conventional frame center time and number of real samples |
| `fundamental_hz`, `harmonic`, `frequency_hz` | Requested F, order h and the nominal frequency hF |
| `amplitude`, `dbfs`, `relative_db` | Peak A[h], its level relative to full scale and its level relative to A[1] |
| `dc_offset` | The fitted constant c, which can differ from the raw sample mean |
| `residual_rms` | RMS of actual minus fitted samples after removing DC and the requested harmonics |
| `thd`, `thd_db` | Linear distortion ratio and its level in dB. Multiply the ratio by 100 for percent. |

All amplitude and ratio levels use `20 log10(value)`. An exact zero gives `-inf`. If A[1] is below 10⁻⁹ (−180 dBFS) the three relative fields are blank to avoid division by a nearly zero reference. A selection shorter than M gives one group with timing, order and frequency filled in and seven blank measurements per row. Any incomplete tail after full windows is ignored.

## Limits

Only the specified harmonic orders enter the distortion ratio. A tone at another frequency, higher harmonics, noise, clock mismatch or a drifting source can raise the residual. On a finite window, part of that additional energy may project onto the fitted components. Compare `residual_rms` as well as `thd`. These measurements describe the digital recording. They do not isolate the source of distortion in the recording chain.

For H orders the cached sine and cosine table takes 8 × M × H bytes, at most 8 MiB. There are two small fixed-size matrix factors. Initializing the model takes order M × H² work. Each later frame uses order M × H + H² work without storing earlier audio.
