# Spectrograms and waveforms

[Quick start](../README.md) · [Export index](exports.md) · [Options](options.md) · [Verification](verification.md)

Run the commands from the extracted project directory. Choose new filenames for repeated runs or use `--force` to replace existing regular outputs.

- [Read a labeled plot](#read-a-labeled-plot)
- [Bring brief sounds and sweeps into focus](#bring-brief-sounds-and-sweeps-into-focus)
- [Draw a Mel spectrogram](#draw-a-mel-spectrogram)
- [See notes across octaves](#see-notes-across-octaves)
- [Brighten a quiet recording](#brighten-a-quiet-recording)
- [See the waveform](#see-the-waveform)
- [Choose a window and frequency grid](#choose-a-window-and-frequency-grid)
- [Compare harmonics on a logarithmic axis](#compare-harmonics-on-a-logarithmic-axis)
- [Zoom in on a recording](#zoom-in-on-a-recording)

## Read a labeled plot

Use `--plot chart.svg` for a portable, labeled spectrogram. The SVG contains the same PNG bytes as `--png`, with vector labels for the time and frequency axes, an amplitude scale in dBFS, and analysis settings. It contains no scripts, requests for external images, or input filename. The SVG can be opened on its own in an image viewer with support for embedded PNG.

Axis ticks identify the centers of the original windows and bins. A one-frame or one-bin selection places its only tick in the center. Image size limits pool the raster while retaining the full axis span. When a pixel combines several cells, its brightest level can come from any of them. Use the CSV for exact coordinates.

## Bring brief sounds and sweeps into focus

```sh
./sweepglass examples/calls.wav --fft 1024 --hop 80 --floor-db -72 \
  --reassign-image --plot focused.svg --png focused.png
```

![Two narrow crossing chirps and three sets of five harmonic curves](../examples/focused.svg)

Compare this to the [ordinary spectrogram](../examples/calls.svg) with the same window and color scale. At frame 64 the two steady tones occupy six visible bins in the original and two in the [reassigned PNG](../examples/focused.png). Both versions have 1,268 columns and 513 rows. The thinner lines make short sweeps easier to follow. Near a crossing, interference can still displace or erase a point.

Each eligible measurement moves to the nearest frame and frequency bin. When several measurements share a pixel the strongest original amplitude sets the color. Use the original spectrum for power measurements. The [display rules](reassignment.md#drawing-the-estimates) cover pooled images, logarithmic axes and edge cases. Add `--reassign` separately to request the numeric coordinates in a CSV.

## Draw a Mel spectrogram

```sh
./sweepglass examples/calls.wav --fft 1024 --hop 80 --mel-bands 80 \
  --display-floor-db -72 --mel-png mel.png --mel-plot mel.svg
```

![Two steady tones, crossing sweeps and three harmonic calls on a Mel frequency scale](../examples/mel.svg)

The [raw PNG](../examples/mel.png) is 1,268 columns by 80 rows. Each row displays the **RMS level of an overlapping frequency band**. The vertical labels give the filter centers in Hz. The lower bands are more closely spaced in Hz, so low-frequency structure takes up more vertical space. Compare the [ordinary FFT plot](../examples/calls.svg).

For exact values, include `--mel mel-levels.csv` in the same command. The [filter guide](mel.md) explains how the powers are computed and why an empty band may look silent. The optional cue, attack, activity and difference strips can appear beneath either spectrogram. Track overlays, reassignment and the logarithmic axis apply only to the ordinary FFT image.

## See notes across octaves

```sh
./sweepglass examples/chords.wav --fft 4096 --window 2048 --hop 64 \
  --min-hz 100 --max-hz 1100 --display-floor-db -34 --ceiling-db -10 \
  --chroma-png chroma.png --chroma-plot chroma.svg
```

![Four groups of bright horizontal pitch-class stripes showing C major, G major, A minor and F major](../examples/chroma.svg)

Read from left to right. In the first chord, C, E and G light up together. In the third chord, G gives way to A. The color scale shows RMS level in dBFS and `--a4-hz` sets the tuning. Levels are absolute, so a quiet chord appears darker than a loud one.

The [raw PNG](../examples/chroma.png) has 481 columns and exactly twelve rows. B is at the top and C at the bottom. `--max-width` keeps the brightest value in each group of frames for each class. A height limit below 12 would merge different classes and is rejected. The SVG can also display WAV cue, onset, event and error strips. See [pitch-class powers](music-guide.md#measure-pitch-classes) for the corresponding CSV.

## Brighten a quiet recording

The first command makes an intentionally quiet copy of the last three calls. Skip it when using your own recording.

```sh
./sweepglass examples/calls.wav --start-s 3.6 --end-s 6.3 --band-gain-db -90 --band-audio quiet.wav
./sweepglass quiet.wav --fft 512 --hop 64 --floor-db -102 --top 1 \
  --png quiet-before.png --peaks quiet-before.csv
./sweepglass quiet.wav --fft 512 --hop 64 --floor-db -102 --top 1 \
  --display-floor-db -138 --ceiling-db -96 --plot quiet.svg --png quiet.png --peaks quiet-peaks.csv
```

| −102 to 0 dBFS | −138 to −96 dBFS |
| --- | --- |
| ![The quiet recording looks nearly black at the original scale.](../examples/quiet-before.png) | ![The adjusted scale reveals five harmonics in each of three calls.](../examples/quiet.png) |

The [labeled view](../examples/quiet.svg) shows the new range. Both runs keep the same peak threshold of −102 dBFS and produce byte-identical tables with [434 detected peaks](../examples/quiet-peaks.csv).

Use `--display-floor-db` to override the image floor and `--ceiling-db` to set the brightest level. The display range must satisfy −240 ≤ floor < ceiling ≤ 0 dBFS. It also controls the vertical scale of a band chart. The JSON plan reports both limits under `image`. Extremely close levels use tick labels relative to the stated ceiling to keep the numbers legible.

## See the waveform

```sh
./sweepglass examples/calls.wav --waveform waveform.svg --envelope envelope.csv
```

![Signed extrema, local means and RMS levels for the demonstration recording](../examples/waveform.svg)

The tallest positive sample is at index 46,611 (2.913 s). The greatest RMS occurs earlier, during the crossing chirps. [Column 418 in the CSV](../examples/envelope.csv) covers samples 37,156 through 37,244 with RMS 0.5663. A single large sample can stand out even where the average level is low.

Use `--columns 400` for a compact overview, or zoom with the time and sample selection flags. Both outputs use the selected signal, including any tail beyond the last full FFT frame. They measure real samples before applying a window. Frequency limits affect only spectral measurements. See [waveform columns and boundaries](channels.md#waveform-columns).

## Choose a window and frequency grid

```sh
./sweepglass examples/calls.wav --window 256 --fft 2048 --hop 64 \
  --start-s 1.15 --end-s 3.35 --top 2 --floor-db -20 --track-gap 8 \
  --tracks padded-tracks.csv --plot padded.svg --overlay-tracks 2
```

The [crossing chirps](../examples/padded.svg) change rapidly. At 16 kHz, a 256-sample Hann window observes 16 ms of audio. A hop of 64 samples moves it forward by 4 ms. Appending 1,792 zeros gives a 2,048-point FFT with a bin spacing of 7.8125 Hz. The two tracks span 547 frames.

A longer window can help resolve two close, steady tones. Zero-padding gives a finer view of the spectrum of the existing window. It adds no time observations. Leave out `--window` to use the full FFT length. See [window length, padding and power](windows.md) and the [tracking comparison](tracking.md#holding-the-fft-grid-fixed).

## Compare harmonics on a logarithmic axis

```sh
./sweepglass examples/calls.wav --fft 1024 --hop 80 --floor-db -72 \
  --log-frequency --min-hz 250 --plot octaves.svg
```

The [octave view](../examples/octaves.svg) spans 250 to 8,000 Hz. Each doubling in frequency has the same vertical distance. `--log-frequency` applies to both the PNG and SVG. It changes only the display. The CSV retains every selected bin, including DC if requested. The display omits DC because its logarithm is undefined. A range containing only DC cannot be plotted logarithmically.

In this view, the image covers half a bin below the lowest positive selected center through half a bin above the highest. Each center contributes to its row on the logarithmic scale. The strongest center in each row wins. A row between widely spaced low bins uses the nearest bin at its geometric midpoint, resolving half-bin ties upward. This makes low tones easier to see without introducing additional spectral resolution.

## Zoom in on a recording

```sh
./sweepglass examples/calls.wav --fft 1024 --hop 80 --top 2 --floor-db -72 \
  --start-s 1.25 --end-s 3.25 --min-hz 1000 --max-hz 5500 \
  --png crossing.png --peaks crossing.csv
```

![Two chirps crossing within the selected time and frequency interval](../examples/crossing.png)

This selects samples 20,000 through 51,999 directly from the WAV and retains bins 64 through 352. The image is 388 columns by 289 rows. The first CSV row belongs to frame 0 of this selection, with `start_sample=20000` and `time_s=1.282` on the original timeline.

Time bounds include samples at or after the start and strictly before the end. Specify decimal seconds with up to nine fractional digits. The reader seeks to the first qualifying sample, clamps an end beyond the recording to the file duration, and rejects an empty interval. A selection starts its own frame grid. Use a start aligned to the original hop to compare the same windows across runs.

Frequency bounds include both endpoints and refer to bin centers. A range may contain a single bin. Both bounds must lie between DC and Nyquist and the range must include at least one bin. A slope at the boundary cannot create a new peak because the peak picker still checks neighbors outside the band. Ranking and `--top` then apply to the selected peaks.
