# Events and attacks

[Quick start](../README.md) · [Export index](exports.md) · [Options](options.md) · [Verification](verification.md)

Run the commands from the extracted project directory. Choose new filenames for repeated runs or use `--force` to replace existing regular outputs.

- [Find bursts in a frequency band](#find-bursts-in-a-frequency-band)
- [Find changes in a steady sound](#find-changes-in-a-steady-sound)
- [Mark attacks for editing](#mark-attacks-for-editing)

## Find bursts in a frequency band

```sh
./sweepglass examples/calls.wav --fft 512 --hop 80 --start-s 3.5 \
  --min-hz 2000 --max-hz 7500 --event-db -32 --event-min 4 --event-gap 3 \
  --events high-calls.csv --labels high-calls.txt \
  --plot marked.svg --waveform marked-wave.svg --mark-events
```

This finds three calls in the last part of the demo. Both the [event table](../examples/high-calls.csv) and [text labels](../examples/high-calls.txt) use the original recording timeline. The labels have three tab-separated fields for import into an editor supporting start time, end time and label text. The same IDs appear below the [waveform](../examples/marked-wave.svg) and spectrogram.

![Three detected calls, with numbered spans under their spectrogram](../examples/marked.svg)

| Event | Start | End | Active frames | Strongest bin at peak power |
| ---: | ---: | ---: | ---: | ---: |
| 1 | 3.6485 s | 4.3335 s | 137 | 2,250 Hz |
| 2 | 4.5485 s | 5.2335 s | 137 | 2,500 Hz |
| 3 | 5.4335 s | 6.1435 s | 142 | 2,843.75 Hz |

A frame is active when `10 log10(band_power)` meets the inclusive `--event-db` threshold. The power comes from the same selected Hann bins as `--features`. Positive detections separated by up to `--event-gap` quiet frames merge. The minimum length and mean power count active frames only. The threshold is independent of `--floor-db` and `--top`.

Use `start_sample` and `end_sample_exclusive` to locate the interval exactly. The first call spans samples 58,376 through 69,335. Boundaries fall midway between neighboring frame centers. These are threshold crossings at the chosen resolution, so adjusting the window, hop or threshold can move them. See [event field definitions and timing](events.md).

## Find changes in a steady sound

```sh
./sweepglass examples/changes.wav --fft 512 --hop 64 --onset-radius 6 --onset-db -30 \
  --flux changes-flux.csv --onsets changes-onsets.csv --events changes-events.csv
```

The [four-note recording](../examples/changes.wav) keeps the same peak amplitude as the frequency changes. The power threshold finds [one continuous event](../examples/changes-events.csv). The [onset table](../examples/changes-onsets.csv) locates all four attacks within one hop, or 3.91 ms, of the programmed times.

| Programmed time | Detected time | Frequency with largest rise |
| ---: | ---: | ---: |
| 0.250 s | 0.2500 s | 512 Hz |
| 0.500 s | 0.4961 s | 1,536 Hz |
| 0.750 s | 0.7461 s | 2,560 Hz |
| 1.000 s | 0.9961 s | 1,024 Hz |

The [flux table](../examples/changes-flux.csv) measures rising and falling changes between adjacent frames. Its first row has no comparison. Each onset is a positive rise at or above the threshold that wins within six frames on either side. Use the [spectral flux guide](flux.md) to choose the threshold and interpret changes caused by noise or vibrato.

## Mark attacks for editing

```sh
./sweepglass examples/changes.wav --fft 512 --hop 64 --onset-radius 6 --onset-db -30 \
  --mark-events --mark-onsets --onset-labels attacks.txt --plot attacks.svg --waveform attacks-wave.svg
```

![A single interval in green spans all four tones. Four orange lines mark the changes in frequency.](../examples/attacks.svg)

Import [the point labels](../examples/attacks.txt) alongside the original audio. The first two fields are identical, so each label marks one instant. The [waveform](../examples/attacks-wave.svg) uses the same onset numbers. The CSV, labels and charts each work independently. [Marker timing and grouping](flux.md#point-labels-and-markers) explain how to read a crowded chart.
