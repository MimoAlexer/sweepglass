# Comparing aligned recordings

Use `--reference original.wav --compare changes.csv` to measure the input against a second WAV. A positive change means the input is louder in that bin. This works for two different files or for two channels read independently from the same file.

## Select matching samples

Both files must have the same sample rate. The input determines the duration, analysis grid, FFT padding and frequency crop. The first reference sample defaults to the selected input's absolute start index. The reference must contain the entire selected interval, including any partial tail. There is no resampling, stretching or automatic delay correction.

If the input is an extract, give `--reference-start N` as the sample index in the original that matches the first selected input sample. In [the example](../examples/tone-change.csv), choosing input sample 1,024 and adding the 8,192 earlier room-tone samples gives 9,216. Use `--reference ... --inspect` to check both half-open sample ranges without processing audio. The `comparison` object describes the reference and `csv.comparison_rows` gives the selected bin count.

Choose the input with `--channel` and the second signal separately with `--reference-channel`. Each defaults to an equal-weight mix. Numeric channel numbers and declared speaker names are supported. Mid and side in the reference use its stored stereo pair. A primary `--pair` applies only to the primary recording. The flag `--allow-float` applies to every WAV read. An external `--noise-file` can also be used in the same run. Comparison uses the unfiltered input, so compare a saved filtered clip in a second invocation to measure the effect of processing.

## Frame measurements

`--compare-frames` uses both selected signals before applying any window or frequency crop. It can run alone or together with `--compare`. The two reports share the decoded sample buffers. The command uses all complete windows. A shorter nonempty selection produces a single row with only real samples in its measurements. See `csv.comparison_frame_rows` in the inspection plan.

| Fields | Meaning |
| --- | --- |
| `frame`, `start_sample`, `reference_start_sample` | Zero-based frame index and exact starts on both timelines |
| `time_s`, `reference_time_s`, `valid_samples` | Nominal window centers in seconds and count of real samples |
| `reference_rms`, `input_rms` | RMS levels including DC |
| `difference_rms`, `difference_peak`, `peak_offset` | RMS and largest absolute difference. Offset of the earliest maximum within the frame, zero for identity |
| `level_change_db` | 20 log₁₀(input RMS / reference RMS) |
| `signal_error_db` | 20 log₁₀(reference RMS / difference RMS) |
| `correlation` | Signed Pearson correlation at zero lag after removing each mean |
| `max_lag`, `lag_samples`, `lag_ms` | Actual search radius and the selected delay of the input relative to the reference |
| `lag_correlation`, `runner_up_abs` | Signed score at the selected lag and largest absolute score at another lag |

A ratio with zero energy on either side is blank. A zero `difference_rms` with no reported peak difference is an exact match at the reported precision. Correlation is blank for a constant channel. The lag estimator also requires four valid samples. Read the [delay guide](delay.md) for normalization and tie handling. The shared `--max-lag` setting applies both to a primary stereo `--delay` and to `--compare-frames` in the same invocation.

A positive lag means the **input is late**. To align the recordings for another run, advance the selected input start by that many samples and retain the original reference start explicitly. For a negative lag, advance the reference start and shorten the input end if necessary. The channel signals are never shifted automatically. A nearly tied runner-up, a repeating waveform, changing lag or an inverted response deserves a closer look before choosing one offset for the entire recording.

## Whole-selection checks

`--compare-summary FILE` writes a JSON object for the selected samples. `--check-error X` sets a tolerance from 0 to 2. You may run either command alone with a reference. Each sample contributes exactly once, including any final partial hop. No FFT, overlap weighting, filtering, estimated delay or gain correction changes these measurements.

| Fields | Meaning |
| --- | --- |
| `version`, `sample_rate_hz`, `channel`, `reference_channel` | Analyzer version, shared rate and signal selections |
| `start_sample`, `reference_start_sample`, `samples` | Absolute starting indices in the input and reference, and common length |
| `changed_samples` | Number of unequal decoded pairs, regardless of tolerance. Positive and negative zero compare equal. |
| `error_limit`, `within_limit`, `exceeded_samples` | Limit, whether all pairs meet it, and number strictly over the limit |
| `first_exceeded_offset`, `last_exceeded_offset` | First and last violating indices, inclusive and relative to the two starts. Both are null when every sample meets the limit. |
| `difference_peak`, `peak_offset` | Maximum absolute error and earliest offset attaining it. Identical signals report zero for both. |
| `difference_mean`, `difference_mae` | Mean signed error (input − reference) and mean absolute error |
| `reference_rms`, `input_rms`, `difference_rms` | RMS levels including DC |
| `level_change_db`, `signal_error_db`, `correlation` | Same definitions as the frame table. Missing ratios or correlations are null. |

For example, an offset of 8 with an input start of 4,096 and a reference start of 12,288 identifies samples 4,104 and 12,296 respectively. Offsets use the sample grid. A zero tolerance checks decoded numerical equality. It does not compare WAV metadata or the original container bytes.

The default report uses a zero tolerance. Only an explicit `--check-error` requests a failing exit status. An absolute difference equal to the limit passes. The comparison retains the rounding remainder of the subtraction, so a value barely over a limit can be displayed as equal to it in binary64. Use `within_limit` for the decision. One PCM16 code is 0.000030517578125 in normalized units.

A successful export with any out-of-tolerance samples returns **3**. A read, write or usage error takes precedence. Both outcomes of a valid check can be silent with `--quiet`. If `--summary` is present, standard output remains the regular input summary and the paired measurements go to the requested JSON file.

## Error ranges

Use `--error-ranges FILE` for CSV or `--error-labels FILE` for three tab-separated columns of start time, end time and label. Choose `--error-limit X` to set the same tolerance in all range and JSON reports without changing the status. Alternatively, use `--check-error X` to make any exceedance return 3. The options are mutually exclusive. The default limit is zero.

Every sample whose absolute difference exceeds the threshold starts or extends a range. By default, the first good sample closes it. With `--error-gap N`, up to N good samples between violations are included. Leading and trailing good samples never extend a range. Counts and peaks still refer only to violations. These measurements use original sample differences before the half-scale conversion for the difference WAV.

| CSV columns | Meaning |
| --- | --- |
| `range_id` | Consecutive number starting at 1. Label text uses the same number. |
| `start_sample`, `end_sample_exclusive` | Absolute input indices, with the end excluded |
| `reference_start_sample`, `reference_end_sample_exclusive` | Same span in the reference |
| `start_s`, `end_s` | Input times with 12 fractional digits, identical to the label file |
| `span_samples`, `exceeded_samples` | Total length including joined gaps, then count over the threshold |
| `peak_sample`, `reference_peak_sample` | Absolute indices of the earliest maximum in each recording |
| `difference_peak` | Absolute magnitude of that error |

If the files match within tolerance, the CSV contains only its header and the label file is empty. Alternating errors and good samples can produce many short intervals. To estimate the maximum number before exporting, use `--reference WAV --inspect` with the intended `--error-gap`. The `csv.error_ranges_upper_bound` field assumes isolated one-sample errors separated by the shortest gap that forces a new range. Storage during analysis stays bounded even when the output is large.

## Difference strips

Use `--mark-errors` with `--waveform`, `--plot` or both. It shares the threshold and gap with `--error-ranges` and `--error-labels`. Markers are computed from the unfiltered samples even if the spectrogram shows only a narrow frequency range. The display never changes the exported CSV, label file or signal.

The waveform and a single-frame spectrogram show the complete sample interval. For multiple frames, the first and last image edges are half a hop beyond their frame centers. Intervals outside that grid appear at the nearest edge. A narrow interval always has at least one unit of visible width. When two visible intervals have less than one SVG unit of space between them, they share a purple marker and a span of IDs. At exactly one unit of separation they remain distinct.

The SVG group `errors` records the threshold, gap, axis, reference start and total number of ranges. Each rectangle retains its original first and last range IDs, absolute input start and end samples, and flags for clipping before or after the image. Independent strips for activity, attacks and WAV cues can appear in the same file.

## Audio comparison

`--pair-audio` and `--difference-audio` each require `--reference`. You can request either WAV alone, both together, or any combination with the reports. The exports are sample-aligned according to the two start positions. A measured delay never changes those positions. If the files drift apart, use the frame table to inspect how quickly that happens.

| Output | Sample values |
| --- | --- |
| `--pair-audio` | Stereo, reference on the left and input on the right |
| `--difference-audio` | Mono, (input − reference) / 2, in that order |

The stereo WAV is useful for reopening with `--delay`, `--stereo` or `--coherence`. Its side channel is (left − right) / 2 and has the opposite polarity to the mono export. The factor of ½ keeps full-scale differences within range. For the corresponding samples and identical grid settings, multiply the mono WAV's RMS by two or its PSD by four to compare against the unscaled difference in the CSV files. Very small floating-point values can round to zero.

Both files store IEEE binary64 samples. Each selected sample is written once, including any tail after the last complete window. Frequency cuts, FFT padding and overlap have no effect on these WAVs. They use the primary input's timeline for copied or detected cues, even if the reference starts elsewhere. Use `--inspect` with the reference to see `comparison.pair_audio` and `comparison.difference_audio`, including [RIFF or RF64 size estimates](channels.md#floating-point-output). Reopen with `--allow-float`.

For a filter applied during the same command, `--residual-audio` is a different signal. It subtracts the filtered PCM32 codes from the original PCM32 codes. The two-file difference instead compares your independently selected signals before any processing in the current command.

## Interpreting the table

| Column | Interpretation |
| --- | --- |
| `bin`, `frequency_hz` | Absolute bin index and center in Hz |
| `frames` | Number of corresponding windows in the averages |
| `reference_psd_per_hz` | One-sided Welch density of the selected reference |
| `input_psd_per_hz` | One-sided Welch density of the selected input |
| `difference_psd_per_hz` | Welch density of input samples minus reference samples |
| `change_db` | 10 log₁₀(input density / reference density) |
| `coherence` | Magnitude-squared coherence, from zero to one |
| `phase_deg` | Input phase minus reference phase, wrapped in degrees |

The three densities use the [same normalization](psd.md) as `--psd`. Multiply each by the bin width `sample_rate / fft` and sum to integrate the corresponding power in a band. The difference is formed in the time domain before windowing. It can reach ±2 for opposite full-scale samples. No integer conversion or clipping intervenes. For two identical digital signals this density is zero. Equal levels with opposite polarity give zero dB change but four times the power in their difference.

The phase follows the cross spectrum `conj(reference) × input`. A delayed input generally has negative phase at low frequencies. A single frame cannot establish coherence. Near-zero channels and cancelling phase can also leave cells blank. The [coherence guide](coherence.md) explains the numerical resolution checks. Change is reported when both densities are positive and the coherence or phase is resolved. A measured coherence of zero is a valid result. `--floor-db` does not censor this table.

Even a one-sample misalignment can produce substantial high-frequency difference power. A constant gain change can preserve both coherence and phase while still producing a large difference. Use the three measures together and verify alignment before drawing conclusions.
