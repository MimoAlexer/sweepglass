# Reading a fractional-octave table

The `--bands` table combines adjacent bins so each positive-frequency group has the same nominal ratio of upper to lower frequency. It uses the same selected signal, FFT, time grid and one-sided Hann power as [Welch averaging](psd.md). Use `--inspect --bands-per-octave 3` to see the exact `csv.band_rows` count for your file.

## Where the boundaries fall

Choose `D` bands per octave with `--bands-per-octave`. The choices are 1, 3 (default), 6, 12 and 24. Index zero denotes 1,000 Hz. For a positive bin center `f` the chosen index and its nominal frequencies are

```text
j      = floor(D × log₂(f / 1000) + 0.5)
lower  = 1000 × 2^((j − 0.5) / D)
center = 1000 × 2^(j / D)
upper  = 1000 × 2^((j + 0.5) / D)
```

A bin belongs to one band, with the lower edge included and the upper edge excluded. DC cannot be placed on a log scale. When selected it occupies the first row with center 0 and blank index and edges. Nominal positive edges stay fixed if the selection clips a group. Groups with no selected bin centers are omitted. A silent group that contains bins is retained.

## Columns

| Columns | Interpretation |
| --- | --- |
| `band_index`, `center_hz`, `lower_hz`, `upper_hz` | Index and nominal placement on the base-two grid |
| `first_bin`, `last_bin`, `bins` | Actual inclusive bin run inside the frequency crop and its length |
| `frames` | Number of analysis frames including silence |
| `mean_power` | Mean of the instantaneous group powers, in squared full-scale units |
| `rms`, `rms_dbfs` | Square root of mean power and its level relative to unit RMS. Zero gives `-inf`. |
| `max_power` | Highest power in this group in any one frame |
| `max_frame`, `max_time_s` | First frame with that exact maximum and the time of its center in the original recording |

Each frame contributes the sum of its selected bin powers in the group. A pair of tones changing in opposite directions may reach their individual maxima at different times. The maximum in the band table uses one frame for all bins. Add `mean_power` across rows to recover the selected time-averaged power. Summing RMS values or levels in dB does not have that property.

## Compare average and maximum levels

Use `--band-plot chart.svg` alone or alongside `--bands powers.csv`. The [example chart](levels-guide.md#read-an-octave-band-chart) uses six bands per octave. Teal bars show `10 log10(mean_power)` and gold marks show `10 log10(max_power)`. A wide gap can indicate an intermittent signal, even when its average is low. Different gold marks may come from different frames.

The vertical scale runs from `--display-floor-db` to `--ceiling-db`, defaulting to `--floor-db` and 0 dBFS. Use [independent display limits](display-guide.md#brighten-a-quiet-recording) to change the scale while keeping the same peak threshold. Below the display floor the bar disappears, while a stronger peak remains visible. A fully silent recording and a recording with all maxima below the floor have separate messages. Neither the crop of the vertical scale nor the rounding of frequency labels changes the table. Open the SVG in a viewer with title tooltips to inspect individual bands.

The horizontal axis follows the logarithm of the nominal centers, with a separate slot at the left for DC. Gaps between occupied positive bands preserve their frequency spacing. For sparse low bins, consider a longer Hann window or fewer bands per octave. For a dense grid, use `--min-hz` and `--max-hz` to focus on a smaller region.

## Resolution and interpretation

The [worked example](levels-guide.md#compare-octave-bands) shows a tone close to a group boundary. Some of its energy falls on both sides because of the window. Longer windows narrow the Hann lobe in Hz for a steady tone. A larger FFT with the same real window gives a finer sampling grid without separating unresolved tones.

These are grouped digital spectra in dBFS. They do not imply a calibrated physical sound-pressure level or a standardized fractional-octave filter response. For a narrow low-frequency band, inspect `bins` before interpreting changes. If it contains just one bin, the result is especially sensitive to tuning and the window length.
