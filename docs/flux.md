# Spectral flux and onsets

Use [the four-note example](events-guide.md#find-changes-in-a-steady-sound) to compare changing frequencies with [intervals above a fixed level](events.md). A sustained note may keep an event open. A switch to another note can create a new onset while the total power hardly moves.

## Read the measurements

Both tables have the same columns. `--flux` writes one row per frame. The first row in a selection has no previous observation and leaves all eight measurement fields blank. `--onsets` includes only the rows that pass the onset rule. A one-frame clip has one flux row and a header-only onset file.

| Fields | Meaning |
| --- | --- |
| `frame` | Zero-based frame number within the selection |
| `start_sample`, `time_s` | Absolute start sample of the current frame and absolute center time in seconds |
| `rise`, `rise_dbfs` | Magnitude of the increases in spectral components, linear RMS units and dBFS |
| `fall`, `fall_dbfs` | Magnitude of the decreases in those components |
| `change`, `change_dbfs` | Combined distance, the hypotenuse of rise and fall |
| `rise_bin`, `rise_hz` | Bin with the largest positive increase and its center frequency. Exact ties go to the lowest bin. Both fields are empty when rise is zero. |

For each [selected Hann bin](psd.md), take the square root of its instantaneous one-sided power. Define d as this nonnegative root in the current frame minus its value in the previous frame. Squaring only after subtraction preserves direction.

```text
rise   = sqrt(sum(max(d, 0)^2))
fall   = sqrt(sum(min(d, 0)^2))
change = sqrt(sum(d^2))
```

The sum spans the selected bins and includes endpoint weighting and the FFT padding correction. The level of each result is `20 log10(value)`. Exact zero gives `-inf`. A transition from silence to a steady signal has rise equal to the square root of the selected frame power. Reversing sample polarity preserves all magnitudes, so a frame and its exact negative have zero change. Flow between frequency bins can increase both rise and fall while overall power stays constant.

## Pick an onset

1. Start with positive rises whose `rise_dbfs` reaches `--onset-db` (default −30 dBFS). This threshold is inclusive, and independent of the event and display thresholds.
2. Compare each candidate with up to `--onset-radius` adjacent frames **on each side** (default 2). Keep it if it has the largest rise and is the earliest occurrence of that value in the neighborhood. The neighborhood ends at the selection boundaries.
3. Read the onset time at the center of the later analysis window. The center sample is `start_sample + window / 2`. A short hop narrows the time grid, while a long window can spread one transition across many observations.

A radius of 0 emits every qualifying change. At radius K any two rows are at least K + 1 hops apart. Neighbor comparisons look at all observed rises, including those that lose to a stronger neighbor. The running detector stores one previous spectrum, a bounded list of recent rises and one pending candidate. It waits at most K additional frames and flushes the last candidate at the end of the selection.

## Point labels and markers

Each `--onset-labels` line has three tab-separated fields. The identical times are the absolute center of the current window in seconds, rounded to 12 places directly from the integer sample index and rate. The text gives a one-based ID and the bin frequency with the largest increase. Load the original WAV when importing these labels, including after a time crop. No detections produce an empty label file.

```text
0.496093750000	0.496093750000	Onset 2 (1536 Hz)
```

Use `--mark-onsets` to add a strip under a spectrogram or waveform, with or without [activity intervals](events.md). Numbering follows onset CSV row order. Spectrogram positions use frame cell centers. Waveform positions use actual center samples relative to the start of the selection. The two scales can differ slightly at the ends because the waveform shows every sample, including a tail that the STFT skips.

A 1,152-unit strip has 192 cells. One orange line shows an isolated onset. If several points share a cell, a purple line stays at the strongest rise, with the earliest exact tie winning. Each group stores the first and last onset numbers and positions, the displayed position, the linear rise and the bin as SVG data attributes. Positions are inclusive, measured in frames or samples according to `data-axis`. Narrow spaces can hide printed numbers. Every onset remains in the text and CSV exports.

## Practical limits

A small hop often reduces the rise between successive windows. Inspect the flux table again after changing the window, hop or band. Restricting the frequency range can separate a high-frequency click from a moving bass line. A steady tone near a bin boundary, noise, vibrato and even a sudden release can produce local rises. The bin of greatest increase may be a sideband. Treat each time as an estimate at the chosen frame resolution. Exact nulls in a mathematical spectrum may appear as tiny nonzero values after a floating-point transform.
