# Inputs, markers and arrays

[Quick start](../README.md) · [Export index](exports.md) · [Options](options.md) · [Verification](verification.md)

Run the commands from the extracted project directory. Choose new filenames for repeated runs or use `--force` to replace existing regular outputs.

- [Check size before exporting](#check-size-before-exporting)
- [Use a 25 ms window](#use-a-25-ms-window)
- [Analyze a long recording](#analyze-a-long-recording)
- [Select a passage by WAV cue](#select-a-passage-by-wav-cue)
- [Keep markers in an exported clip](#keep-markers-in-an-exported-clip)
- [Turn detections into WAV markers](#turn-detections-into-wav-markers)
- [Compare stored cues with measured attacks](#compare-stored-cues-with-measured-attacks)
- [Save numerical arrays](#save-numerical-arrays)
- [Keep the spectrum and axes together](#keep-the-spectrum-and-axes-together)

## Check size before exporting

For a directory of recordings, [inspect a whole batch](batch-guide.md#check-a-collection-without-writing-files) with one command.

```sh
./sweepglass examples/calls.wav --fft 1024 --hop 80 --inspect
```

`--inspect` validates the WAV structure and prints a JSON plan to stdout. It decodes no samples and creates no output files. You can supply the same time, frequency, channel, FFT, hop, peak count and image limits you intend to use. Leave out file destinations, `--quiet` and `--force`.

For the example, the plan reports 1,268 frames, 513 bins, 16 ignored tail samples and 650,484 spectrum rows. The count excludes the CSV header. The exact peak count depends on the signal, so `peak_rows_upper_bound` assumes the maximum possible number of local maxima within the selected band, capped at `--top`. A plan with `image.fits_limits` set to `false` is still valid. Reduce the image with `--max-width` or `--max-height`, or export only tables. The plan also gives the number of waveform columns and envelope rows after capping `--columns` at the number of real samples. The JSON includes `csv.coherence_rows`, `csv.delay_rows` and `csv.stereo_rows` when a channel pair is available and `null` otherwise. The `pair` object gives the two resolved channel numbers. It omits the input filename.

## Use a 25 ms window

For a 16 kHz recording, 400 samples cover 25 milliseconds. A hop of 160 samples gives a new observation every 10 milliseconds.

```sh
./sweepglass examples/calls.wav --fft 512 --window 400 --hop 160 \
  --mel-bands 26 --end-sample 16000 --features-npz speech-grid.npz
```

The [feature archive](../examples/speech-grid.npz) covers the first second of the synthetic recording. The 98 complete frames start at samples 0 through 15,520. Their centers run from 12.5 ms to 982.5 ms. The last window ends at sample 15,920, leaving 80 unused samples. Each row contains 26 filter powers, 13 coefficients, 13 slopes and 13 accelerations. See [array layout](mel.md#feature-arrays) and [time and frequency grids](windows.md).

To use the same durations across sample rates, give milliseconds and let the command choose a transform length.

```sh
./sweepglass examples/calls.wav --fft auto --window-ms 25 --hop-ms 10 \
  --mel-bands 26 --end-s 1 --features-npz ms-grid.npz
```

On this recording the two commands produce byte-identical archives. At 48 kHz, the duration-based command selects a 1,200-sample window, 480-sample hop and 2,048-point FFT. For a new recording, use the same controls with `--inspect` to see the exact sample counts. See [duration rounding](windows.md#specify-durations) for rates where the conversion is inexact.

## Analyze a long recording

Use `--inspect` to check the container, total samples, frame count and expected export sizes before processing a large file. RF64 stores the data size in 64 bits. The [compact RF64 fixture](../examples/field.wav) uses the same structure as a long field recording. This command reads two exact windows.

```sh
./sweepglass examples/field.wav --fft 1024 --hop 1024 \
  --start-sample 512 --end-sample 2560 --top 2 --peaks rf64-peaks.csv
```

Samples are numbered from zero in each channel. The start is inclusive and the end is exclusive. The two windows start at samples 512 and 1,536. Both contain peaks at 750 Hz and 2,250 Hz. Either bound is optional. Choose sample indices, seconds or cue IDs for a selection, keeping both endpoints in the same unit.

For long takes, preview a small interval first. Limiting image width controls memory, but the analyzer still computes every selected frame and writes full-resolution CSVs. The integer `start_sample` field is authoritative if a very large time coordinate loses floating-point precision. See [RF64 input and verification](rf64.md).

## Select a passage by WAV cue

List the markers in [a recording with six cues](../examples/cue-notes.wav). Then use the IDs at the start and end of the last note to listen to it and measure its pitch.

```sh
./sweepglass examples/cue-notes.wav --cues cues.csv
./sweepglass examples/cue-notes.wav --start-cue 90 --end-cue 0 --fft 2048 --hop 2048 \
  --cues cue-window.csv --audio cue-note.wav --pitch cue-pitch.csv
```

The [full table](../examples/cues.csv) shows that cue 90 is at sample 6,144 and cue 0 is at 10,240. The [clip](../examples/cue-note.wav) contains 4,096 samples of [C♯4](../examples/cue-pitch.csv). The [selected table](../examples/cue-window.csv) keeps the two coincident start markers, the halfway marker and the end marker. Audio ends immediately before that last sample. See [cue positions and limits](cues.md).

## Keep markers in an exported clip

```sh
./sweepglass examples/cue-notes.wav --start-cue 90 --end-cue 0 --copy-cues \
  --audio marked-note.wav
./sweepglass marked-note.wav --cues rebased.csv
```

The [marked clip](../examples/marked-note.wav) has the same samples as the plain clip. Its [marker table](../examples/rebased.csv) begins at zero and ends at sample 4,096. The original cue IDs still work for later cuts. `--copy-cues` also works on filtered and aligned audio. Aligned stereo markers follow the first channel of the selected pair. See [marker timing](cues.md#copying-markers).

## Turn detections into WAV markers

Find the four attacks in a recording, embed a marker at each one, then measure the strongest tone between the second and third markers.

```sh
./sweepglass examples/changes.wav --fft 512 --hop 64 --onset-radius 6 --onset-db -30 \
  --embed-cues onsets --audio attack-markers.wav
./sweepglass attack-markers.wav --cues attack-markers.csv
./sweepglass attack-markers.wav --start-cue 2 --end-cue 3 --fft 4096 --hop 4096 \
  --top 1 --peaks second-attack.csv
```

Reopening the [marked audio](../examples/attack-markers.wav) gives [four points](../examples/attack-markers.csv). The middle pair spans samples 8,128 through 12,223. The [strongest tone](../examples/second-attack.csv) is 1,536 Hz at amplitude 0.499985. Use `--embed-cues events` to mark intervals of activity or `--embed-cues notes` to mark accepted pitches. Each stores the start of the interval. See [generated markers](cues.md#generated-markers) for timing and size limits.

## Compare stored cues with measured attacks

```sh
./sweepglass examples/cue-notes.wav --fft 1024 --hop 128 --max-hz 1400 \
  --plot cue-chart.svg --waveform cue-wave.svg --mark-cues
./sweepglass examples/attack-markers.wav --fft 512 --hop 64 --onset-radius 6 --onset-db -30 \
  --mark-events --mark-onsets --mark-cues --plot cue-arrival.svg
```

The [waveform](../examples/cue-wave.svg) and [spectrogram](../examples/cue-chart.svg) show the two coincident cues at the start of C♯4. In the [second plot](../examples/cue-arrival.svg), the four stored cues match the redetected attacks exactly. The sustained sound above the activity threshold spans all four. The [cue guide](cues.md#chart-positions) explains grouped markers and points outside the frame grid.

## Save numerical arrays

```sh
./sweepglass examples/calls.wav --fft 1024 --hop 80 --start-sample 5120 \
  --end-sample 7104 --min-hz 500 --max-hz 2500 \
  --matrix levels.npy --complex-matrix phasors.npy
```

The [amplitude matrix](../examples/levels.npy) and [complex matrix](../examples/phasors.npy) have 13 frames and 129 columns covering 500 through 2,500 Hz. The first frame is centered at 0.352 s. Column 16 is bin 48 at 750 Hz, with amplitude 0.5000046. Column 112 is bin 144 at 2,250 Hz.

Load either file with `numpy.load("levels.npy", mmap_mode="r", allow_pickle=False)`, changing the filename for the complex array. Sweepglass itself needs no NumPy installation. The [grid description](../examples/grid.json) records the axes. The [matrix guide](matrices.md) shows how to recover time and frequency coordinates or invert a full complex frame.

## Keep the spectrum and axes together

```sh
./sweepglass examples/calls.wav --fft 1024 --hop 80 --start-sample 5120 \
  --end-sample 7104 --min-hz 500 --max-hz 2500 --npz session.npz
```

The [compressed dataset](../examples/session.npz) contains the same complex matrix as the previous example, along with the exact frame starts, center times, bin indices, frequencies and settings. Neither the input filename nor its path appears in the archive.

```python
import json
import numpy as np

with np.load("session.npz", allow_pickle=False) as recording:
    settings = json.loads(recording["metadata"].tobytes())
    row = recording["spectrum"][0]
    i = int(np.abs(row).argmax())
    print(recording["time_s"][0], recording["frequency_hz"][i], abs(row[i]))
```

This prints the first frame's center, 0.352 s, and its strongest tone, 750 Hz at amplitude 0.5000046. For very large files use the standalone NPY matrices to read individual rows by memory mapping. See [archive contents](matrices.md#compressed-dataset).
