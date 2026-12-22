# Comparison and regression checks

[Quick start](../README.md) · [Export index](exports.md) · [Options](options.md) · [Verification](verification.md)

Run the commands from the extracted project directory. Choose new filenames for repeated runs or use `--force` to replace existing regular outputs.

- [Compare two recordings](#compare-two-recordings)
- [Check timing and errors over time](#check-timing-and-errors-over-time)
- [Test a copy against a reference](#test-a-copy-against-a-reference)
- [Locate differences in an audio editor](#locate-differences-in-an-audio-editor)
- [See differences on the timeline](#see-differences-on-the-timeline)
- [Save the largest errors as WAV markers](#save-the-largest-errors-as-wav-markers)
- [Listen to the difference between recordings](#listen-to-the-difference-between-recordings)

## Compare two recordings

To see how processing changed the recording, pass the treated WAV as the input and the original WAV as its reference. These two commands measure the background and the desired tone over the same 53 windows.

```sh
./sweepglass examples/reduced.wav --reference examples/noisy-take.wav \
  --fft 1024 --hop 256 --start-sample 1024 --end-sample 15360 \
  --min-hz 496 --max-hz 528 --compare hum-change.csv
./sweepglass examples/reduced.wav --reference examples/hum.wav --reference-start 9216 \
  --fft 1024 --hop 256 --start-sample 1024 --end-sample 15360 \
  --min-hz 3056 --max-hz 3088 --compare tone-change.csv
```

| Component | Change | Squared coherence | Phase difference |
| --- | ---: | ---: | ---: |
| [512 Hz background](../examples/hum-change.csv) | −24.00 dB | 1 | 0° |
| [3,072 Hz signal](../examples/tone-change.csv) | 0.00 dB | 1 | 0° |

The first reference starts at the same sample as the treated clip. The second recording includes 8,192 earlier samples of room tone, so its matching segment starts at 9,216. The measured background dropped by 24 dB despite perfect coherence. A fixed gain can leave this measure unchanged. See [alignment and the difference spectrum](comparison.md).

## Check timing and errors over time

Use a second WAV with `--reference`, or open the same stereo file twice to compare its two channels. The first command measures the input's delay relative to the reference. The second trims the leading 12 samples from the late channel in one frame and checks the remaining 500 samples.

```sh
./sweepglass examples/alignment.wav --channel 2 \
  --reference examples/alignment.wav --reference-channel 1 \
  --fft 512 --hop 512 --max-lag 32 --compare-frames sync.csv
./sweepglass examples/alignment.wav --channel 2 \
  --reference examples/alignment.wav --reference-channel 1 \
  --start-sample 524 --end-sample 1024 --reference-start 512 \
  --fft 512 --max-lag 32 --compare-frames sync-trimmed.csv
```

In [the first table](../examples/sync.csv), frame 1 places the input 12 samples late, or 0.75 ms at 16 kHz. The [trimmed table](../examples/sync-trimmed.csv) reports zero lag and correlation 1. The difference RMS remains nonzero because the channels have different levels and DC offsets. In frame 4, two matching scores tie. The reported lag alone cannot distinguish those echoes.

The level and error measurements always use the original paired samples. The estimated lag is a diagnostic. See [frame measurements and delay signs](comparison.md#frame-measurements).

## Test a copy against a reference

Use `--check-error` to test the maximum absolute sample difference. An exact-copy check uses zero. For an intentionally changed signal, choose a tolerance in normalized sample units. The first command allows 0.12, and the second checks that the original recording's selected channel survived a format conversion exactly.

```sh
./sweepglass examples/reduced.wav --reference examples/noisy-take.wav \
  --start-sample 4096 --end-sample 12288 --check-error 0.12 \
  --compare-summary check.json
./sweepglass examples/before-after.wav --allow-float --channel 1 \
  --reference examples/noisy-take.wav --reference-start 4096 --check-error 0 --quiet
```

Both commands exit 0. In [the report](../examples/check.json), 7,680 of 8,192 samples changed. The largest absolute difference is 0.117113, first seen at offset 8. Lower the tolerance to 0.11 and 1,536 samples exceed it. That run exits **3** after writing the requested reports. Use a new report name or `--force` when repeating the command.

The [whole-selection report](comparison.md#whole-selection-checks) includes the tail after the last full window. A comparison without `--check-error` reports differences without assigning a failure status.

## Locate differences in an audio editor

Find where the two channels differ by more than 0.2. Combine nearby differences when at most 40 samples separate them, so one pulse produces one editor label.

```sh
./sweepglass examples/alignment.wav --channel 2 \
  --reference examples/alignment.wav --reference-channel 1 \
  --error-limit 0.2 --error-gap 40 \
  --error-ranges mismatches.csv --error-labels mismatches.txt
```

The [six ranges](../examples/mismatches.csv) contain 51 samples above the threshold. The second starts at sample 742 and ends just before 760. Nine of its 18 samples exceed the limit. Import the [matching labels](../examples/mismatches.txt) into an editor at the start of the original input WAV.

Use `--error-limit` for a report regardless of the differences. To also get status 3 on an exceedance, replace it with `--check-error`. Read the [interval definitions](comparison.md#error-ranges).

## See differences on the timeline

Draw the six intervals from the previous example under each chart. Both views show the input signal. The strip underneath compares it with the reference.

```sh
./sweepglass examples/alignment.wav --channel 2 \
  --reference examples/alignment.wav --reference-channel 1 \
  --error-limit 0.2 --error-gap 40 --mark-errors --fft 128 --hop 8 \
  --waveform differences-wave.svg --plot differences-plot.svg
```

![Six numbered difference ranges beneath the input signal and RMS level](../examples/differences-wave.svg)

Range 6 appears below a quiet part of the input. The pulse is present only in the reference, so the comparison still catches it.

The [spectrogram](../examples/differences-plot.svg) uses frame centers for its time grid. The waveform covers the complete selection. In both files, each marker's title gives the corresponding [CSV range](../examples/mismatches.csv) number and exact input samples. A group of nearby marks shares a label. Read [how edges are handled](comparison.md#difference-strips).

## Save the largest errors as WAV markers

To jump directly to the strongest mismatch in each range, save the difference WAV with `--embed-cues error-peaks`. Reopen it to list the markers.

```sh
./sweepglass examples/alignment.wav --channel 2 \
  --reference examples/alignment.wav --reference-channel 1 \
  --error-limit 0.2 --error-gap 40 --embed-cues error-peaks \
  --difference-audio marked-errors.wav
./sweepglass marked-errors.wav --allow-float --cues error-points.csv
```

[The six points](../examples/error-points.csv) in the [marked track](../examples/marked-errors.wav) use the same IDs as the intervals. Range 2 begins at sample 742 and its largest difference occurs at 745. For the earlier position, use `--embed-cues errors`. The threshold is applied before the mono difference is halved. See [cue limits and timing](cues.md#generated-markers).

## Listen to the difference between recordings

Save the original on the left and the treated signal on the right. Open the separate mono difference to hear where the two files diverge. This example uses the middle half-second of the same recordings.

```sh
./sweepglass examples/reduced.wav --reference examples/noisy-take.wav \
  --start-sample 4096 --end-sample 12288 \
  --pair-audio before-after.wav --difference-audio difference.wav
./sweepglass difference.wav --allow-float --fft 8192 --hop 8192 \
  --top 1 --peaks difference.csv
```

The [stereo pair](../examples/before-after.wav) retains both signals at full precision. The [difference WAV](../examples/difference.wav) contains (treated − original) / 2. This puts even opposite full-scale samples within range. Its [strongest peak](../examples/difference.csv) is the 512 Hz hum at amplitude 0.05856. Double that value to recover the magnitude of the change.

These are IEEE binary64 WAVs. Use `--allow-float` to reopen either file. For playback in an editor that requires integer PCM, use `--audio` on the difference WAV. See [sample coverage, signs and markers](comparison.md#audio-comparison).
