# Audio extraction and noise reduction

[Quick start](../README.md) · [Export index](exports.md) · [Options](options.md) · [Verification](verification.md)

Run the commands from the extracted project directory. Choose new filenames for repeated runs or use `--force` to replace existing regular outputs.

- [Normalize a recording](#normalize-a-recording)
- [Listen to an interval](#listen-to-an-interval)
- [Listen to a frequency band](#listen-to-a-frequency-band)
- [Reduce a steady background](#reduce-a-steady-background)
- [Use a separate noise recording](#use-a-separate-noise-recording)
- [Handle a burst in the reference](#handle-a-burst-in-the-reference)
- [Listen to what the filter removed](#listen-to-what-the-filter-removed)

## Normalize a recording

Write a level-adjusted copy and measure it again. The [six-channel source](../examples/program.wav) includes a powerful subwoofer channel. This deliberately high target makes the peak constraint visible.

```sh
./sweepglass examples/program.wav --loudness-mode program --target-lufs -4 \
  --normalized-audio leveled.wav --loudness leveled.json
./sweepglass leveled.wav --allow-float --loudness-mode program \
  --loudness leveled-check.json --true-peaks leveled-peaks.csv
```

| Result | Value |
| --- | ---: |
| Input program | −10.84 LUFS |
| Requested gain | +6.84 dB |
| Applied gain | +5.02 dB |
| Output program | −5.81 LUFS |
| Highest output peak, LFE | −1.00 dBTP |

The [report](../examples/leveled.json) includes the gain plan and the levels measured after applying it. The [reopened WAV report](../examples/leveled-check.json) gives the same integrated result. The [per-speaker peak table](../examples/leveled-peaks.csv) identifies the limiting channel. The [normalized WAV](../examples/leveled.wav) keeps all six speaker positions and the original sample rate.

Use `--loudness-mode pair` to preserve two chosen channels as stereo, or the default `signal` to normalize a mono selection. Set `--ceiling-dbtp` to change the default −1 dBTP limit. See [rendering and verification](loudness.md#write-and-remeasure-a-copy) for gain limits and behavior at the gate.

## Listen to an interval

```sh
./sweepglass examples/calls.wav --start-sample 58376 --end-sample 69336 \
  --audio first-call.wav
```

[Listen to the first call](../examples/first-call.wav) from the event table. This clip contains 10,960 samples, or 0.685 seconds, at the original 16 kHz rate. Its first sample is index 58,376 in the recording. Reanalyzing the clip starts a new timeline at zero.

Use `--channel` to isolate one speaker, audition a stereo difference signal or average channels. The audio export includes the complete selected time range at all frequencies. Frequency bounds leave the `--audio` export unchanged. The file contains mono signed 32-bit PCM. Source metadata is omitted by default. Use `--copy-cues` to retain numeric markers. Use [audio output details](channels.md#audio-output) for rounding, file size and RF64 behavior.

## Listen to a frequency band

The first second of the demo contains two simultaneous tones. These commands split the bins into two disjoint groups and reconstruct each as audio.

```sh
./sweepglass examples/calls.wav --fft 1024 --hop 256 --end-s 1 \
  --max-hz 1484.375 --band-audio low-tone.wav
./sweepglass examples/calls.wav --fft 1024 --hop 256 --end-s 1 \
  --min-hz 1500 --band-audio high-tone.wav
```

Compare the [750 Hz tone](../examples/low-tone.wav) and the [2,250 Hz tone](../examples/high-tone.wav). Bin 95 is 1,484.375 Hz and bin 96 is 1,500 Hz. These exports cover all 513 bins exactly once. The demo adds their 16,000 sample pairs back together and checks the result against the original recording.

Use a hop no larger than half the Hann window length. The command reports clipped samples. If any occur, add `--band-gain-db -6` and export to a fresh filename. A sharp boundary can cause ringing, and adjacent bands can both contain part of the same tone. The [reconstruction notes](reconstruction.md) explain how to choose a band and read the results.

## Reduce a steady background

The [example recording](../examples/hum.wav) starts with half a second of a 512 Hz hum. A 3,072 Hz tone enters at sample 8,192. Measure the background in the first half second and reduce it in the last second.

```sh
./sweepglass examples/hum.wav --fft 512 --hop 128 --noise-range 0:8192 --start-sample 8192 \
  --reduction-db 24 --noise-factor 1.25 --noise-profile background.csv \
  --band-audio reduced.wav --audio noisy-take.wav
./sweepglass noisy-take.wav --fft 8192 --hop 8192 --start-sample 4096 --end-sample 12288 \
  --top 2 --peaks noisy-take.csv
./sweepglass reduced.wav --fft 8192 --hop 8192 --start-sample 4096 --end-sample 12288 \
  --top 2 --peaks reduced.csv
```

Compare the [original excerpt](../examples/noisy-take.wav) with the [processed clip](../examples/reduced.wav). The [reference profile](../examples/background.csv) averages 61 frames. In the middle half-second, the [original](../examples/noisy-take.csv) and [processed](../examples/reduced.csv) peaks show a 24 dB drop at 512 Hz with the 3,072 Hz amplitude still at 0.375. Including the edges, the signal-to-noise ratio against the known clean tone improves from 9.54 to 32.47 dB.

Choose a reference containing only the background you want to suppress. A mismatched reference can remove parts of the wanted signal. See [the method and controlled trials](noise.md).

## Use a separate noise recording

If the take has no quiet passage, use a reference WAV at the same sample rate. These commands prepare a [reference clip](../examples/room-tone.wav) from the example and apply it to the take.

```sh
./sweepglass examples/hum.wav --end-sample 8192 --audio room-tone.wav
./sweepglass examples/noisy-take.wav --fft 512 --hop 128 --noise-file room-tone.wav \
  --noise-channel 1 --reduction-db 24 --noise-factor 1.25 \
  --noise-profile external-background.csv --band-audio external-reduced.wav
```

The resulting profile and audio are byte-identical to the preceding example. An external reference uses its own channel selection and the complete file by default. Add `--noise-range` to use a smaller part of it. [Reference setup](noise.md#separate-recordings) covers routing and sample rates.

## Handle a burst in the reference

This [reference](../examples/burst.wav) contains an accidental burst of the wanted tone. Compare the two estimators on exactly the same input and settings.

```sh
./sweepglass examples/noisy-take.wav --fft 512 --hop 128 --noise-file examples/burst.wav \
  --noise-estimator mean --reduction-db 24 --noise-factor 1.25 \
  --noise-profile mean-noise.csv --band-audio mean-reduced.wav
./sweepglass examples/noisy-take.wav --fft 512 --hop 128 --noise-file examples/burst.wav \
  --noise-estimator robust --reduction-db 24 --noise-factor 1.25 \
  --noise-profile robust-noise.csv --band-audio robust-reduced.wav
./sweepglass mean-reduced.wav --fft 8192 --hop 8192 --start-sample 4096 --end-sample 12288 \
  --top 2 --peaks mean-peaks.csv
./sweepglass robust-reduced.wav --fft 8192 --hop 8192 --start-sample 4096 --end-sample 12288 \
  --top 2 --peaks robust-peaks.csv
```

| Estimator | 512 Hz hum | 3,072 Hz wanted tone | Listen |
| --- | ---: | ---: | --- |
| [Mean](../examples/mean-peaks.csv) | 0.007887 | 0.023661 | [Mean output](../examples/mean-reduced.wav) |
| [Median of block means](../examples/robust-peaks.csv) | 0.007887 | 0.375000 | [Robust output](../examples/robust-reduced.wav) |

These are peak amplitudes measured over the same middle half-second. The median works here because only a minority of blocks contain the burst. For changing backgrounds, check the [estimator tradeoffs](noise.md#robust-estimation) and listen to the processed clip.

## Listen to what the filter removed

```sh
./sweepglass examples/noisy-take.wav --noise-file examples/room-tone.wav --fft 512 --hop 128 \
  --noise-factor 1.25 --reduction-db 24 --residual-audio removed.wav --band-audio retained.wav
./sweepglass removed.wav --fft 8192 --hop 8192 --start-sample 4096 --end-sample 12288 \
  --top 1 --peaks removed.csv
```

The [removed track](../examples/removed.wav) is dominated by [512 Hz](../examples/removed.csv). It adds back to the [retained track](../examples/reduced.wav) to recover every one of the 16,384 original PCM32 values. Listen for wanted material in this difference before applying a filter to a long take.

`--residual-audio` works by itself, with the same parameters as `--band-audio`. The residual includes the effect of gain changes and any excluded bands. Check its separate clipped-sample count before attempting exact reconstruction. See [residual arithmetic](reconstruction.md#residual-audio).
