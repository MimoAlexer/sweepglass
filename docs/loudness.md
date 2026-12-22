# Loudness over time

[Worked example](levels-guide.md#measure-loudness-over-time) · [Options](options.md) · [Verification](verification.md)

Use `--loudness FILE` for one integrated result and `--loudness-history FILE` to locate changes. Both outputs follow the chosen signal and sample range. Sample rates from 8,000 through 384,000 Hz are supported.

## Which signal is measured

Choose the signal with `--loudness-mode`. The transform window, frequency range, peak filters and image settings have no effect on these readings.

| Mode | What the meter receives |
| --- | --- |
| `signal` (default) | One signal from `--channel`. The default `mix` averages the stored channels first. |
| `pair` | Two independently filtered channels with equal weights. Stereo uses the stored pair. Use `--pair` with names or numbers for another layout. |
| `program` | All supported speakers. Unmasked mono and stereo use unit weights. More channels require a declared speaker mask. |

In `pair` and `program`, each active channel has a separate K-weighting filter. The meter multiplies each filtered **power** by its weight, sums across channels and applies the time windows and gates once to the combined power. Equal-and-opposite channels can cancel completely in `mix` or `mid`. Their powers add in `pair`. Compare [the front pair with a full 5.1 recording](levels-guide.md#measure-a-multichannel-recording) or check [stereo levels](channels-guide.md#check-what-disappears-in-mono).

For a declared layout, `program` gives FL, FR and FC weight 1, SL, SR, BL and BR weight 1.41, and LFE weight 0. Other speaker positions and LFE-only programs are rejected. To meter an individual speaker, select `--channel` in `signal` mode. An explicit `pair` gives both members weight 1 even when one is LFE. The decoder still checks every stored sample, including unused speakers.

In either multichannel mode, `--inspect` and the report include a `channel_weights` array in stored order. A simultaneous spectrogram or audio export still follows its own `--channel` setting.

Levels are expressed in LUFS, with power measured after K-weighting. A change of 1 LU corresponds to 1 dB. These estimates describe digital audio. They do not measure acoustic sound pressure or calibrated playback volume.

## Time grid

The K-weighting filter starts at rest at the first selected sample. Its two stages are the De Man high-frequency shelf and high-pass filters. State continues across all input reads. The CSV advances by tenths of a second. A boundary at tick `j` is sample `ceil(j × rate / 10)` relative to the selection. With rates such as 11,025 Hz, consecutive intervals can differ by one sample. The averages weight each sample equally.

| CSV column | Meaning |
| --- | --- |
| `tick` | One-based count of completed tenths |
| `end_sample_exclusive`, `end_s` | Absolute end of this interval in the input file, in samples and seconds |
| `momentary_lufs` | Mean-square level over the last four tenths |
| `short_term_lufs` | Mean-square level over the last 30 tenths |

The history starts at the first full tenth. A clip shorter than one tenth yields a CSV header only. Missing windows, silence and levels below −240 LUFS leave empty cells. The last partial tenth is checked for input errors but excluded from the level windows. The report records its length in `unused_tail_samples`. There is no silence padding.

## Integrated level

For positive weighted mean power P, the meter reports −0.691 + 10 log₁₀(P). It uses overlapping 400 ms windows with a 100 ms step. A complete silent block counts toward `momentary_blocks` even if it contributes no energy to the integrated measurement.

1. Keep blocks at or above −70 LUFS. Their number is `absolute_blocks`.
2. Average those powers. Set `relative_gate_lufs` to the level of that average minus 10 LU. The higher of the two gates is `effective_gate_lufs`.
3. Average the powers of the remaining `integrated_blocks` and convert that average to `integrated_lufs`.

If no block survives the first gate, both computed gates and the integrated result are null. The maximum momentary and short-term readings use all measured windows, independent of either gate. Each maximum is null if its column has no numerical readings.

## Read the timeline

`--loudness-plot FILE` draws a self-contained SVG. Teal follows momentary levels and gold follows three-second levels. The dashed white line is integrated loudness. The dotted line is its effective gate. These rules are omitted if the gate has no qualifying blocks. An empty plot explains whether the clip lacks a complete 400 ms window or has no measurable levels.

Time starts at zero for the selection. Each point is placed at the end of its actual measurement window, including sampling-rate rounding. Absent readings break the line. The chart keeps up to 90 LU in view, widening further if the gate requires it. A note indicates when very low points sit on the bottom edge. The CSV retains the unclamped values.

For a long recording, `--columns N` sets the number of time buckets, default 1,152 and maximum 16,384. The renderer divides all complete tenths evenly among the buckets. For each curve and bucket, it retains the first, last, earliest minimum and earliest maximum readings in chronological order. Duplicate ticks are drawn once. At most four points per bucket survive, so some short segments can disappear. A gap between retained points is never bridged. Use the history CSV for a reading at every tick.

The SVG uses the same integrated block buffer and size limit as the JSON report. Combined exports share a meter and read the input selection once.

## Loudness range

Use `--loudness-range` with `--loudness FILE` to compare the quieter and louder sections of a recording. The extra `loudness_range` object uses a separate set of windows and gates. It leaves integrated loudness and the history CSV unchanged.

1. Take the short-term level at 3 seconds, 4 seconds and every subsequent whole second from the selection start. Each reading covers the preceding three seconds. The count is `windows`.
2. Keep readings at or above −70 LUFS. Average their **linear powers** and set the relative gate 20 LU below that mean level. Apply the higher of this gate and −70 LUFS. The counts after each step are `absolute_windows` and `gated_windows`.
3. Sort the remaining levels in LUFS. For a percentile fraction `p`, interpolate linearly at index `p × (n − 1)`, counting from zero. The 10th and 95th percentiles are `low_lufs` and `high_lufs`. Their difference is `range_lu`.

If no window qualifies, the computed gates, percentiles and range are null. With one qualifying window the percentiles coincide and the range is zero. Check the count before comparing short clips. Analyzers that sample more often or use histograms can report a different spread.

Use `--inspect --loudness-range` to see `range_windows` and `range_buffer_bytes`. Each whole-second reading reserves an additional eight bytes up to 838,859 readings. Sorting reuses that storage. [Try the two crescendos](levels-guide.md#compare-quiet-and-loud-passages).

## Plan a constant gain

`--target-lufs X` adds a `gain_plan` to the JSON report. The target is between −70 and 0 LUFS. Use `--ceiling-dbtp DB` between −30 and 0 dBTP to specify headroom. The default is −1 dBTP. The plan by itself does not alter any audio or other measurements.

The peak is the largest [four-times grid estimate](channels.md#intersample-peaks) across the signals that will receive the same gain. In `signal` mode it follows the selected mono signal, including any averaging. For `pair` it considers both selected speakers. For `program` it considers **all** stored channels, including LFE. The loudness calculation still gives LFE zero weight.

| Field | How to read it |
| --- | --- |
| `requested_gain_db` | Target LUFS minus measured integrated LUFS |
| `peak_limit_db` | Ceiling dBTP minus `input_peak_dbtp` |
| `gain_db` | Smaller of the requested gain and the peak limit |
| `gain_linear` | Positive multiplier for each sample, adjusted for rounding at the ceiling |
| `peak_limited` | True when the peak limit is strictly below the requested gain |
| `estimated_lufs`, `estimated_peak_dbtp` | Original levels shifted by the chosen gain |

An empty integrated result leaves gain and output estimates null. A positive peak is still reported. The estimates assume the same windows remain in the integrated measurement after scaling. A change near the absolute gate can change the result. Peak headroom applies to the four-times grid. Neither a limiter nor dynamic compression is involved. [Try an attainable target and a capped target](levels-guide.md#plan-a-level-change).

## Write and remeasure a copy

`--normalized-audio FILE` requires `--target-lufs`. It multiplies every output sample by the single `gain_linear` from the plan. The result is a binary64 floating-point WAV. Use `--allow-float` when reopening it.

| Mode | Output layout |
| --- | --- |
| `signal` | Selected mono waveform, including a mix, mid or side if requested |
| `pair` | Two channels, in the exact order selected by `--pair` or stereo file order |
| `program` | All stored channels in source order, with the original speaker mask when present |

Signal and pair files omit the speaker mask. A masked program uses WAVE_FORMAT_EXTENSIBLE. The writer chooses RIFF or RF64, retains the selected sample count and rate, and supports [copied or detected cues](cues.md). Other outputs, including audio, history and the plot, still describe the original input.

The first pass measures the input and plans gain. The second seeks back on the same open file, applies that gain and meters the exact binary64 output before publication. Keep the source unchanged during both passes. The original loudness block buffer is released before the second pass. Output staging fails if an integer-time value exceeds full scale or the remeasured four-times peak exceeds the ceiling beyond floating-point rounding.

With `--loudness FILE`, the `normalized_audio` object reports the output channel count, numeric mask (0 when absent), integrated level and estimated peak in dBTP. Read this measured level alongside the estimate. In one test, attenuation to a nominal −67 LUFS left 7 of 19 measured windows in the gate. The result was −63.58 LUFS. A sufficiently quiet result can have a null integrated level. The tool applies no iterative correction.

If the **source** has no integrated level, rendering fails with exit code 2 before any outputs are published. Use a plan alone to inspect a short, silent or very quiet selection. [Run the 5.1 example](audio-guide.md#normalize-a-recording).

## Cost and independent checks

Use `--inspect` to see the `loudness` plan and exact count of complete windows. The history writer stores only 30 time slices. For the final relative gate, the JSON report reserves one binary64 value for each complete momentary block. The 8,388,608-block cap bounds this buffer to 64 MiB. The plan reports `summary_fits_limits` and `summary_buffer_bytes`. A longer interval can still be analyzed with the history writer alone.

The native tests check filter responses, sliding averages, eligibility, clock rounding and the allocation boundary. An independent direct-form filter in the CLI tests checks the actual reported levels. The optional `make loudness-interop` compares a local FFmpeg `ebur128` run across the mono demo, original and normalized 5.1 recordings and five stepped fixtures. The same check independently decodes all 307,200 normalized channel samples and compares their bytes. On the test machine the largest discrepancy was 0.000500 LU across 600 window levels, and 0.005434 LU across eight integrated readings. The implementation keeps unquantized block powers. Filter arithmetic, rounding and gate boundaries can differ between analyzers.
