# Measurement summary

`--summary` prints one JSON document to standard output. It analyzes the selected channel, time interval and frequency range. The command works on its own and alongside exports. Keep `--inspect` for planning without decoding samples.

Use `--summary-file FILE` to keep that document alongside a plot or table. It accepts the same peak filters and can run on its own. The filename is checked against the input, any references and other destinations. An existing regular file requires `--force`. Use `--quiet` with a file-only export to suppress completion text.

## Reading the result

| Object | Interpretation |
| --- | --- |
| `version`, `sample_rate_hz`, `channel` | Program version, recording rate and selected signal. Mid or side also includes the two resolved channel numbers under `pair`. |
| `selection` | Absolute zero-based source start, exclusive end and number of samples per channel. |
| `stft` | Periodic Hann settings, bin spacing, number of frames, unused tail and any right padding on short selections. |
| `signal` | Real samples, including a final partial hop. Peak means largest absolute sample. The peak index is the earliest matching absolute sample number. |
| `band` | Energy and spectral shape of the time-averaged one-sided power spectrum in the requested band. |
| `peaks` | Local maxima of the aggregate amplitude spectrum, strongest first. |

The signal includes DC. AC RMS removes the mean. Crest factor is 20 log₁₀(peak / RMS). Silence yields null for dBFS levels and crest factor. The first selected sample is the earliest peak in an all-zero signal. Digital rail counts for the individual stored channels remain available in [channel statistics](channels.md#channel-measurements).

The band RMS is the square root of the sum of [Welch mean powers](psd.md). The centroid, bandwidth, 85% rolloff and flatness describe that same average spectrum. Computing a centroid independently in each frame and taking its average can give a different value. Windowing, silence and the last unused hop can all make the band RMS different from the signal RMS, even when all bins are included. With zero band power its dB value and shape fields are null.

## Peak ranking

For each bin, take the square root of the mean squared coherent amplitude over all frames. Include frames where the amplitude was zero. A steady tone can outrank a short, louder burst. The peak list applies the usual [local maximum rules](peaks.md) to this aggregate spectrum, comparing both neighbors before cropping.

- `rms_amplitude` is the RMS of measured bin amplitudes. A steady, centered sine with peak 0.5 gives approximately 0.5 here.
- `dbfs` is 20 log₁₀ of that amplitude. `max_amplitude` is the largest individual frame value in the bin.
- `max_frame` starts at zero in the selection and keeps the earliest maximum. `max_time_s` is the nominal Hann center on the original time axis.
- `--top`, `--floor-db`, `--prominence-db` and `--peak-spacing-hz` apply to the aggregate ranking. The frequency is the measured bin center. For isolated off-grid tones use a separate [refined peak table](estimator.md).

The [example summary](../examples/summary.json) covers the first second of the bundled recording. Its peak amplitudes reflect the short lead-in and fades. Reproduce the reference with `make demo`.

## Streaming and errors

No paths or arbitrary input text enter the JSON. Numeric fields use finite JSON numbers, with null for undefined measurements. The meter visits each real sample once and the aggregate uses one accumulator for every nonnegative FFT bin. Storage is independent of recording length.

When `--summary` is requested, the JSON replaces the ordinary status text. Request both `--summary-file FILE` and `--summary` to get identical bytes in both places. The aggregate is computed once. Diagnostics stay on standard error. A file failure prevents the success document from being printed. If writing standard output itself fails after publication, any completed files remain in place. Omit `--quiet` with `--summary`. Only use `--force` when also naming export files.
