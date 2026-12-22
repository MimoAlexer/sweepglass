# Channel selection and stereo alignment

[Quick start](../README.md) · [Export index](exports.md) · [Options](options.md) · [Verification](verification.md)

Run the commands from the extracted project directory. Choose new filenames for repeated runs or use `--force` to replace existing regular outputs.

- [Read a floating-point WAV](#read-a-floating-point-wav)
- [Save a full-precision mono copy](#save-a-full-precision-mono-copy)
- [Select a speaker by name](#select-a-speaker-by-name)
- [Choose a channel pair](#choose-a-channel-pair)
- [Check individual channel levels](#check-individual-channel-levels)
- [Find peaks between samples](#find-peaks-between-samples)
- [Check what disappears in mono](#check-what-disappears-in-mono)
- [Compare stereo channels by frequency](#compare-stereo-channels-by-frequency)
- [Measure stereo delay](#measure-stereo-delay)
- [Apply a measured delay](#apply-a-measured-delay)

## Read a floating-point WAV

```sh
./sweepglass examples/floating.wav --allow-float --inspect
./sweepglass examples/floating.wav --allow-float --channel side --fft 1024 \
  --floor-db -220 --top 1 --peaks float-side.csv --audio float-side.wav
```

The [64-bit stereo example](../examples/floating.wav) carries a strong common signal and a quiet 512 Hz tone with opposite signs in the two channels. The [side measurement](../examples/float-side.csv) recovers the tone at −204.70 dBFS. The [PCM32 export](../examples/float-side.wav) is silent because that amplitude is less than half a PCM32 step.

`--allow-float` accepts finite IEEE samples from −1 through +1, including either endpoint. It applies to the input, comparison reference and any external noise recording. No sample gain or clipping is applied during decoding. A nonfinite or out-of-range value in any decoded channel aborts the export. Use `--channel-stats` to check every sample in the selected interval. A header-only inspection does not read sample values. See [float input and output precision](channels.md#floating-point-input).

## Save a full-precision mono copy

```sh
./sweepglass examples/floating.wav --allow-float --channel side --float-audio precise-side.wav
./sweepglass precise-side.wav --allow-float --fft 1024 --floor-db -220 --top 1 --peaks reopened.csv
```

The [binary64 copy](../examples/precise-side.wav) keeps the tiny side signal from the preceding example. Reopening the file gives the [same measurement](../examples/reopened.csv) down to the last exported digit. This is useful when passing differences between channels to a second analysis.

Use `--float-audio` on any supported input. It preserves the selected signal at the internal precision before windowing or filtering, including a final partial hop. `--allow-float` is needed when reading a float file. Add `--audio` in the same command to save a PCM32 version as well. Both copies support `--copy-cues` and `--embed-cues`. The `float_audio` object in `--inspect` reports the output size and container. See [format details](channels.md#floating-point-output).

## Select a speaker by name

```sh
./sweepglass examples/surround.wav --inspect
./sweepglass examples/surround.wav --channel SR --fft 1024 --hop 1024 \
  --top 1 --peaks surround.csv
```

The [six-channel example](../examples/surround.wav) stores 20 valid bits per 24-bit word. Its speaker order is `FL FR FC LFE SL SR`. Selecting `SR`, the right side speaker, finds 1,536 Hz in all four windows. Channel number 6 gives the same measurements. The LFE channel contains an 80 Hz tone.

Speaker names come from the file's declared mask. If `input.speakers` is `null`, use a channel number or `mix`. See [speaker names and PCM precision](channels.md).

## Choose a channel pair

```sh
./sweepglass examples/surround.wav --pair SL,SR --channel side --fft 1024 --hop 1024 \
  --top 2 --peaks side-pair.csv --stereo side-stereo.csv --aligned-audio sides.wav
```

The [5.1 recording](../examples/surround.wav) puts the side speakers in channels 5 and 6. The command extracts that [stereo pair](../examples/sides.wav) at full level. Its [stereo report](../examples/side-stereo.csv) shows near-zero correlation. The [difference signal](../examples/side-pair.csv) has two peaks, at 1,280 and 1,536 Hz, each with amplitude 0.25.

Use `--pair 5,6` if you know the channel positions. The order sets left and right. `--channel side` computes half the difference, while `--channel mid` computes the pair average. `--channel mix` still averages every channel. See [routing rules](channels.md#ordered-pairs).

## Check individual channel levels

```sh
./sweepglass examples/soundcheck.wav --channel-stats channel-stats.csv
```

In this [four-channel sound check](../examples/soundcheck.wav), both front channels reach each digital limit for eight samples. Their negative peaks occur at samples 256 and 512. The center channel stays at +0.125, so its AC RMS is zero. All 2,048 LFE samples are silent. Compare the [channel report](../examples/channel-stats.csv).

The report covers every stored channel once across the selected time range, including any samples beyond the last complete FFT window. Combining it with a spectrum of a single speaker leaves these rows unchanged. Runs at the digital limits can flag possible clipping. They do not establish its cause. The [measurement guide](channels.md#channel-measurements) defines every column.

## Find peaks between samples

The [48 kHz stereo example](../examples/intersample.wav) puts a 12 kHz tone on the left and a quieter 1 kHz tone on the right. The left waveform reaches its peaks halfway between samples.

```sh
./sweepglass examples/intersample.wav --true-peaks true-peaks.csv
```

| [Report](../examples/true-peaks.csv) | Stored peak | Estimated peak | Above full scale |
| --- | ---: | ---: | --- |
| Left | −1.43 dBFS | +1.58 dBTP | Yes |
| Right | −6.02 dBFS | −6.02 dBTP | No |

The left estimate occurs at sample 1200 plus two quarters, about 25.01 ms. For the exact position and method, see [intersample peaks](channels.md#intersample-peaks). The [accuracy check](channels.md#accuracy-check) explains why a four-times grid can still miss a continuous peak.

## Check what disappears in mono

```sh
./sweepglass examples/balance.wav --fft 1024 --hop 1024 --channel side \
  --stereo balance.csv --peaks side-peaks.csv --top 1 --floor-db -70
```

The [stereo fixture](../examples/balance.wav) places a 512 Hz tone into five successive windows. In frame 1 both channels are loud, but averaging them produces silence. The [stereo table](../examples/balance.csv) shows exactly how much power the average retains. The side spectrum recovers the missing 512 Hz tone.

| Frame | Right channel relative to left | Correlation | Side power fraction |
| ---: | --- | ---: | ---: |
| 0 | Identical | 1 | 0 |
| 1 | Opposite polarity | −1 | 1 |
| 2 | Quarter-cycle shift | 0 | 0.5 |
| 3 | Silent | blank | 0.5 |
| 4 | Both silent | blank | blank |

`--channel mid` analyzes `(L + R)/2`, the same as `mix` for stereo. Use `--channel side` for `(L − R)/2`. Either view can drive the images, peaks, tracks, pitch and features. Both views and `--stereo` need a pair. Stereo recordings default to the first and second stored channels. Use `--pair` on a wider recording.

The stereo table always uses the selected pair, even with a separate channel or frequency selection for the other exports. Each row starts with `frame,start_sample,time_s,valid_samples`. The four RMS levels use real unwindowed samples, including any DC offset. Correlation removes the mean from each channel and stays blank if either is constant. Side fraction is `side_rms² / (mid_rms² + side_rms²)`, the fraction of average per-channel power lost by mono averaging. It is undefined for complete silence. Unequal channel levels and DC can produce different results from correlation alone.

## Compare stereo channels by frequency

```sh
./sweepglass examples/phase.wav --fft 256 --hop 256 --min-hz 256 \
  --max-hz 2048 --coherence coherence.csv
```

The [stereo example](../examples/phase.wav) puts four tones in both channels. Read the [coherence table](../examples/coherence.csv) at the four tone centers.

| Frequency | What changes on the right | Squared coherence | Phase |
| ---: | --- | ---: | ---: |
| 256 Hz | Half the amplitude | 1 | 0° |
| 512 Hz | Opposite polarity | 1 | 180° |
| 1,024 Hz | Quarter-cycle delay | 1 | −90° |
| 2,048 Hz | Polarity alternates every frame | 0 | blank |

A consistent polarity reversal can have perfect coherence and disappear entirely when averaged to mono. The phase column distinguishes it from a matching signal. With only one analysis frame, coherence is blank. The table uses the same ordered pair as `--stereo`. See [the cross-spectrum and its limits](coherence.md).

## Measure stereo delay

```sh
./sweepglass examples/alignment.wav --fft 512 --hop 512 --max-lag 32 --delay delay.csv
```

The [test recording](../examples/alignment.wav) places short pulses at known times in two channels. Positive `lag_samples` means the right channel arrives later. Negative `correlation` means the strongest match has reversed polarity.

| Frame | Right channel | Lag | Correlation |
| ---: | --- | ---: | ---: |
| 0 | Same timing | 0 ms | +1 |
| 1 | 12 samples late | +0.75 ms | +1 |
| 2 | 20 samples early | −1.25 ms | +1 |
| 3 | 9 samples late, inverted | +0.5625 ms | −1 |
| 4 | Equally strong echoes at ±16 samples | −1 ms | +0.7071 |
| 5 | Constant level | blank | blank |

In [row 4](../examples/delay.csv), `runner_up_abs` equals the absolute best score. Either delay is plausible. Look for a strong, distinct match on several neighboring frames before using a lag. The [delay guide](delay.md) covers repeated tones, short frames, signs and scoring. Its [noise experiment](delay.md#choose-a-range-using-noisy-examples) shows when a smaller search radius helps.

## Apply a measured delay

Frame 3 in the [delay table](../examples/delay.csv) has a right-channel lag of 9 samples and a score of −1. Pass that lag with its original sign and reverse the polarity of the right channel. Then measure the saved file to check the result.

```sh
./sweepglass examples/alignment.wav --start-sample 1536 --end-sample 2048 \
  --lag-samples 9 --invert-right --aligned-audio aligned.wav
./sweepglass aligned.wav --fft 512 --max-lag 32 --delay aligned-delay.csv
```

The [new copy](../examples/aligned.wav) contains 503 overlapping pairs. The [second measurement](../examples/aligned-delay.csv) reports zero lag and +1 correlation. Both channels retain their original gain. The operation uses a single integer lag across the selection. It does not correct drift. All other exports in the first command still describe the source. See [sample mapping and clipping](delay.md#save-an-aligned-copy).
