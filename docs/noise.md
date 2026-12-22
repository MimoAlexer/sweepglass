# Reducing a stationary background

Start with a passage that contains just the noise. Listen for changes in level, tone and microphone position. A quiet phrase of the wanted recording can still teach the filter to remove that phrase.

1. Use the [waveform](channels.md#waveform-columns) or a [cue table](cues.md) to find the absolute sample bounds.
2. Use `--noise-range FIRST:END`. Both numbers are per-channel sample indices counted from zero. The first sample is included, the end is excluded. The pair must fit inside the input and cover at least one complete window.
3. Choose the material to keep with the usual time, sample or cue selection. The two ranges may overlap. The noise reference uses the same selected signal and the same FFT, window and hop as the main passage.
4. Request `--noise-profile FILE` to inspect the reference, `--band-audio FILE` for filtered audio, or both. Use `--audio FILE` for a level-matched comparison at unity gain. Listen to [the residual](reconstruction.md#residual-audio) with `--residual-audio FILE`. Meter, chart and detector outputs still measure the original passage. Run the tool again on the processed WAV to measure the result.

`--inspect` reports the selected reference, frame count, unused reference tail, attenuation controls and profile row count without reading PCM samples. The reference pass reads all complete Hann windows. Trailing samples that cannot form a full window do not enter the estimate. The decoder seeks back before starting ordinary analysis. The two passes use bounded memory.

## Separate recordings

Use `--noise-file FILE` to learn from another take. The sample rates must match so each FFT bin represents the same frequency. The reference may use a different PCM width or number of channels. Match the microphone position and recording gain if possible. Full-scale normalization alone cannot compensate for different recording levels.

By default the reference uses every complete window of its channel average. Set `--noise-channel` to `mix`, a one-based number, a named speaker from the reference mask, or `mid` or `side` for a two-channel file. It is independent of `--channel` and `--pair` on the main take. An optional `--noise-range` now refers to the reference WAV. Main time and cue bounds still select the output passage in the main take.

With an external file, `--inspect` reports its container, rate, sample count, stored and valid bits, channel count and selected channel under `noise_reference`. The paths stay out of the JSON. The two source files are protected against output replacement even under `--force`.

## Robust estimation

The default `--noise-estimator mean` averages all complete reference frames. With `--noise-estimator robust`, Sweepglass splits the K frames into G = min(K, 31) consecutive blocks. Each block gets floor(K/G) frames and the first K mod G blocks get one extra. Every frame contributes. Overlapping frames can share actual audio samples even across block boundaries.

For each bin, average the squared raw magnitudes within each block and take the median of the G means. If G is even, take the average of the two middle means. Each block gets one vote. There is no correction for the statistical bias of a median. The profile column changes to `median_block_power`. RMS and dBFS use this estimate. The CSV uses the same power scale as the mean profile. Inspection reports `estimator` and `blocks` in robust mode.

The method reduces the influence of a short transient. It can underestimate broad random noise or fail to model changes that appear in only a few blocks. If most blocks contain the wanted signal, it can still be attenuated. Try finding a cleaner passage first. The robust method stores at most 31 arrays of N/2 + 1 double-precision powers, just under 8 MiB at the largest FFT, in addition to the current block accumulator.

In the [burst example](../examples/burst.wav) the 61 frames form 30 two-frame blocks and one single frame. The 3,072 Hz component appears in fewer than half. Its [mean](../examples/mean-noise.csv) bin power is about 0.05305. The [median](../examples/robust-noise.csv) is zero at this bin. The continuous 512 Hz hum appears in every block.

## Controls

The default `--noise-factor 1` subtracts the estimated background power from each selected bin. Increasing this multiplier suppresses more background and can also erase weak parts of a signal. `--reduction-db 18` caps the reduction of an individual retained bin at 18 dB. Set either control to zero for a comparison with ordinary band filtering. A completely silent reference also leaves the selected band unchanged.

Try smaller attenuation first if tones acquire a watery texture. Stationary noise in the same bins as a wanted source is difficult to separate. The operation can cause audible artifacts and cannot recover detail absent in the recording. Keep the original. Check the clip counter and lower `--band-gain-db` if needed.

## Computation

Let M be the periodic Hann window length, N the FFT length and K the number of complete reference frames. Each reference frame is windowed, optionally zero-padded, and transformed. For bin k, B is the average of the K raw squared complex magnitudes or the selected robust estimate. The CSV uses the same one-sided energy convention as [Welch averaging](psd.md).

| Column | Value |
| --- | --- |
| `bin` | Nonnegative FFT index k inside the selected band |
| `frequency_hz` | k × rate / N |
| `mean_power` | B × c / (N × 3M/8), where c is one at DC and Nyquist and two elsewhere |
| `rms` | Square root of the reported power |
| `rms_dbfs` | 20 log₁₀ of RMS, or `-inf` for zero |

For an output frame let P be the raw squared magnitude, F the noise factor and D the attenuation limit. Multiply the retained complex coefficient by this nonnegative real gain.

```text
floor = 10^(-D / 20)
gain  = max(floor, sqrt(max(0, 1 - F × B / P)))
```

A zero reference power gives unity gain. A zero input bin remains zero. Each conjugate pair shares its gain. DC and Nyquist are scaled once. Frequency limits still remove excluded bins completely. The inverse transform uses [weighted overlap-add](reconstruction.md) including the partial edge frames. The dB setting limits bin gain. Attenuation measured across a whole recording can differ. For a silent reference the full-band writer can skip the planned synthesis transforms. The printed count reflects work performed.

## Measured tradeoffs

Run `make noise-sweep` for a reproducible comparison, or `python3 tools/noise_sweep.py ./sweepglass --csv` for rows. Each case contains a clean 800 to 1,200 Hz chirp mixed with noise. The last three cases use identical target samples. Only the learning passage changes.

The table measures output SNR in dB against the clean chirp with a 512-sample Hann window and FFT, hop 128, rate 16 kHz and an 18 dB reduction limit. Every score includes all 24,000 reconstructed samples. The baseline uses factor zero and reproduces the input PCM32 words exactly.

| Learning passage | Baseline | F = 1 | F = 2 | F = 4 |
| --- | ---: | ---: | ---: | ---: |
| Independent broadband noise of matching level | 2.60 | 7.40 | 11.62 | 16.74 |
| Matching 120 and 240 Hz hum | 2.72 | 20.25 | 20.49 | 20.51 |
| Unrelated 1 kHz tone | 2.72 | 2.59 | 2.29 | 2.07 |
| Hum plus the wanted chirp | 2.72 | 15.83 | 11.57 | 6.58 |

The unrelated tone overlaps the chirp and leaves the hum in place. With a contaminated reference, raising the factor from one to four costs over 9 dB of SNR. These are controlled examples. Different signals and noise statistics can produce different results.
