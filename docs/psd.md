# Welch power spectral density

The `--psd` table estimates how signal power is distributed across frequency over the selected time range. It averages the squared magnitudes of the same Hann-windowed transforms used in the spectrogram. The default hop is one fourth of the window, so adjacent transforms overlap. Sweepglass retains DC and uses no detrending.

## Reading the file

One row represents one selected bin. Its number remains absolute even when the band starts above DC.

| Field | Meaning |
| --- | --- |
| `bin`, `frequency_hz` | Original FFT index and its center frequency |
| `bin_width_hz` | Sample rate divided by FFT length |
| `frames` | Number of windows averaged, including silence |
| `mean_power` | Arithmetic mean of this bin's mean-square contributions |
| `psd_per_hz` | Mean power divided by bin width in Hz |
| `psd_dbfs_hz` | 10 log₁₀ of density, or `-inf` for zero |
| `max_amplitude` | Highest measured linear peak amplitude of this bin over all frames |
| `max_frame`, `max_time_s` | Earliest frame attaining the maximum and its nominal center in seconds from the beginning of the WAV |

A silent bin retains maximum amplitude zero and frame zero. A selection shorter than the Hann window contributes one padded window with the normal full Hann normalization. A trailing partial frame after complete frames is ignored. The display floor, image scaling, peak count, refinement and logarithmic axis never change the values.

## Normalization

For window w, sample rate R and windowed complex DFT X, one frame's contribution to density is

```text
P[k] = c[k] × |X[k]|² / (R × sum(w²))
c[k] = 1 at DC and Nyquist, 2 for all other bins
```

For a periodic Hann of length `M` and an FFT of length `N`, `sum(w²) = 3M/8`. With the amplitude A reported by `--spectrum`, the same expression is `(M/N) × A² / (3 × bin_width_hz)` at interior bins and twice that at the endpoints. The accumulator averages in linear units using compensated sums. Decibel conversion follows the average.

Multiply each linear density by its bin width and sum the rows. This gives the average of the `--features` band powers on the same frame grid. For a full-band export, the result is the frame average of `sum(w² x²) / sum(w²)`. Overlap and the window weights mean this can differ from the unwindowed RMS squared of the entire recording.

## Interpreting a tone

With equal Hann and FFT lengths, a sinusoid exactly at an interior bin places power in the center and its two neighbors. Extra grid points from zero-padding sample the full lobe between these frequencies and beyond. The [three-bin example](../examples/tone-psd.csv) integrates to about 0.1250023 in squared full-scale units. Its peak amplitude is about 0.5. A tone between bins can spread farther. Use a band wide enough to contain the signal when comparing powers from different FFT sizes.

The density is relative to digital full scale. Acoustic sound pressure, microphone sensitivity and analog gain require separate calibration.
