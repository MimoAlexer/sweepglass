# Peak frequency and phase

[Quick start](../README.md) · [Export index](exports.md) · [Options](options.md) · [Verification](verification.md)

Run the commands from the extracted project directory. Choose new filenames for repeated runs or use `--force` to replace existing regular outputs.

- [Estimate a tone between bins](#estimate-a-tone-between-bins)
- [Filter nearby peaks](#filter-nearby-peaks)
- [Locate a click or a tone inside one window](#locate-a-click-or-a-tone-inside-one-window)
- [Measure frequency from phase change](#measure-frequency-from-phase-change)

## Estimate a tone between bins

```sh
./sweepglass examples/fractional.wav --fft 1024 --top 1 --refine --peaks refined.csv
```

The [test tone](../examples/fractional.wav) has a known frequency of 997.3 Hz and amplitude 0.5. The strongest bin is 64 at 1,000 Hz. The optional estimate uses both neighbors to resolve the offset and compensate the Hann amplitude loss. Here the CLI measures amplitude 0.490445 at 1,000 Hz and estimates amplitude 0.5000001 at 997.29997 Hz. See the [one-row result](../examples/fractional.csv).

`--refine` appends `estimated_hz,estimated_amplitude,estimated_dbfs` to the peaks CSV. The original columns, ranking, threshold, spectrogram and complete-bin export are unchanged. Reading neighbors from outside a selected band allows estimates for its boundary bins. Estimated frequencies may fall just outside the band.

These estimates assume an isolated, nearly stationary sinusoid. Neighboring tones and rapidly changing signals can bias a plausible fit. Incomplete input frames and peaks within three natural frequency intervals of either endpoint get empty estimate fields. A three-bin shape check also rejects inconsistent lobes. The [estimator notes](estimator.md) describe the formula and tests.

## Filter nearby peaks

The [single 997.3 Hz tone](../examples/fractional.wav) shows why a peak count can exceed the number of tones. With 256 real samples and a 4,096-point FFT, several sidelobes of the Hann window become visible. First measure the peaks, then set a minimum spacing, then require at least 30 dB of prominence.

```sh
./sweepglass examples/fractional.wav --fft 4096 --window 256 --hop 64 --top 12 \
  --min-hz 600 --max-hz 1400 --prominence-db 0 --peaks peak-contrast.csv
./sweepglass examples/fractional.wav --fft 4096 --window 256 --hop 64 --top 12 \
  --min-hz 600 --max-hz 1400 --prominence-db 0 --peak-spacing-hz 150 --peaks peak-spaced.csv
./sweepglass examples/fractional.wav --fft 4096 --window 256 --hop 64 --top 12 \
  --min-hz 600 --max-hz 1400 --prominence-db 30 --peak-spacing-hz 150 --peaks peak-isolated.csv
```

| Setting | Peaks per frame | Total rows |
| --- | ---: | ---: |
| [Report prominence only](../examples/peak-contrast.csv) | 9 | 117 |
| [At least 150 Hz apart](../examples/peak-spaced.csv) | 3 | 39 |
| [At least 30 dB prominent and 150 Hz apart](../examples/peak-isolated.csv) | 1 | 13 |

Every retained main peak is still bin 255 at 996.09375 Hz. `--refine` can estimate the tone between bins. Both filters apply before `--top` and also affect tracks and overlays. A large spacing can hide real neighboring tones. The [peak selection guide](peaks.md) explains the comparison and the column order.

## Locate a click or a tone inside one window

```sh
./sweepglass examples/click.wav --fft 512 --hop 64 --min-hz 2048 --max-hz 2048 \
  --floor-db -90 --reassign --spectrum click-time.csv
./sweepglass examples/fractional.wav --fft 1024 --hop 256 --top 1 \
  --phase --reassign --peaks assigned.csv
```

One click at sample 1,555 falls in eight overlapping windows. In [the timing table](../examples/click-time.csv) their eight different `time_s` values lead to the same `reassigned_time_s` of 94.91 ms. Multiplying by 16,384 Hz recovers the sample position. The chosen 2,048 Hz bin is just one slice through the broadband click.

The [one-frame tone](../examples/assigned.csv) measures 997.30007 Hz even though the nearest bin is 1,000 Hz and there is no previous frame for `instant_hz`. Use `--reassign` with either spectral CSV to append within-frame position, absolute time and frequency. Original rows and magnitudes stay intact. The [reassignment guide](reassignment.md) explains blank cells, numerical limits and overlapping sounds.

## Measure frequency from phase change

```sh
./sweepglass examples/fractional.wav --fft 256 --hop 64 --top 1 \
  --peaks phase-peaks.csv --phase --refine
```

In the [phase example](../examples/phase-peaks.csv), the 997.3 Hz tone lands closest to bin 16 at 1,000 Hz. The `estimated_hz` column uses the current frame's Hann lobe. Starting with frame 1, `instant_hz` estimates frequency from the phase change in bin 16 over the last 4 ms. The two estimates describe the same steady tone using different evidence.

`--phase` adds `phase_rad,instant_hz` to `--peaks` and `--spectrum`. Peak rows put these fields after any `--refine` values and before optional prominence. Silence leaves phase blank. The instantaneous estimate also needs a usable previous frame. It can wrap to the wrong frequency when a signal moves quickly. See [phase conventions and timing](phase.md).
