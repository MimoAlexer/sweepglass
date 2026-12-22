# Localizing spectral energy

For a short event, a row's `time_s` identifies the center of the analysis window. The click in [this example](../examples/click-time.csv) occurs 19 samples after one center and 45 samples before the next. Both windows contain evidence of its position. Reassignment uses the samples inside each window to recover that position. For a steady tone the same calculation estimates its frequency even in the first frame.

## Reading the columns

Add `--reassign` to `--peaks`, `--spectrum` or both. The following columns come last, after any optional estimates, phase and prominence. They refer to the **original** bin in that row.

| Column | Meaning |
| --- | --- |
| `reassigned_offset_samples` | Estimated sample position relative to the window start. The unshifted periodic Hann center is `window / 2`. |
| `reassigned_time_s` | Absolute seconds from the start of the WAV, including any selection offset. |
| `reassigned_hz` | Local frequency in Hz. It may fall outside the original bin or the requested frequency crop. |

Use the integer `start_sample` and relative offset together for high precision in very long RF64 files. For example, a frame beginning at 1,280 with an offset of 275 locates sample 1,555. The [997.3 Hz example](../examples/assigned.csv) has a phase angle but no previous frame. It can still produce both reassigned coordinates.

Peak selection, ranks, original amplitudes and crop membership use the ordinary STFT. The same source bin has the same reassigned coordinates in both CSVs. Zero coefficients, amplitudes strictly below `--floor-db`, nonfinite estimates, positions outside `[0, valid_samples)` and frequencies outside DC through Nyquist leave **all three** cells blank. Floating point frequency excursions up to `1e-10 * sample_rate` at either boundary clamp to that boundary. The display floor has no effect on these tests. An empty cell differs from a valid estimate at DC.

## Calculation

For FFT length `N`, window length `M`, rate `R` and local sample index `n`, form three negative-sign Fourier transforms. Zero-pad each to `N` and use the same scaling for all three.

```text
w[n] = sin²(π n/M)
X    = FFT(x[n] w[n])
T    = FFT(x[n] (n − M/2) w[n])
D    = FFT(x[n] (π/M) sin(2π n/M))

offset    = M/2 + real(T[k] / X[k])
time_s    = (start_sample + offset) / R
frequency = R (k/N − imag(D[k] / X[k]) / (2π))
```

The derivative is that of the continuous Hann formula with respect to sample position. The implementation packs the two real auxiliary signals into one additional complex FFT and reuses its buffers. A single isolated impulse multiplies both the ordinary and time-weighted transforms by the same complex phase, so the offset recovers its position. The derivative has a real ratio for the impulse. Its energy spans frequencies and no one band describes its pitch.

## Drawing the estimates

`--reassign-image` applies the same coordinate calculation to a PNG or SVG spectrogram. It shares the additional transform with `--reassign` when you request both. It leaves numeric exports unchanged. With `--inspect` it adds `image.reassigned` set to true and performs no transforms.

1. Consider source bins in the selected display range. A logarithmic plot omits DC. Only measurements with valid coordinates and sufficient amplitude for `--floor-db` are eligible.
2. Express time as a shift of `(offset − M/2) / hop` frames. Round to the nearest integer and add to the original frame index. Clamp to the first and last available frame centers. This can collect several estimates from near a selection edge in its first or last column.
3. Round `frequency × N / R` to the nearest bin. Discard destinations outside the display range. In both rounding steps, a tie within 10⁻⁸ of a half step goes toward the higher index.
4. Apply the usual column and row limits after relocation. A logarithmic low-frequency bin can cover multiple display rows. Each pixel keeps the highest original source amplitude mapped there. The display floor and ceiling convert this amplitude to a color. A blank pixel has the floor color.

The [focused plot](../examples/focused.svg) and [ordinary plot](../examples/calls.svg) share a time grid, frequency axis and amplitude scale. Increasing the analysis threshold can remove points even if the display floor stays fixed. Track overlays, event and onset markers and stored cues retain their own original coordinates. Use the CSV estimates for numerical work and the ordinary spectrum or PSD to quantify power. Moving several measurements to the same pixel and choosing their maximum does not conserve power.

## Choosing an estimate

- Use `--refine` for the frequency **and amplitude** of a well-separated sinusoidal peak.
- Use `--phase` to measure phase change across consecutive frames at the same bin.
- Use `--reassign` for within-window timing or a frequency estimate from one frame. It works with both of the other flags.

For mixed or cancelling sounds, ratios describe their combination. Deep spectral nulls can produce unstable results even if a coordinate passes the bounds checks. Raise `--floor-db` or inspect stronger bins. The Hann's first sample has zero weight. A click exactly at a window's first sample needs another overlapping frame to be visible. The ordinary tail and short-clip rules still apply.
