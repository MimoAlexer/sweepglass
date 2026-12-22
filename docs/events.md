# Band activity events

An event is an interval of frames whose selected band contains enough energy. It can represent a noise burst, chord, call, tone or several sounds at once. The result depends on the band, analysis window, hop, channel and level threshold. It does not identify the sound source.

Use [spectral flux and onsets](flux.md) to find sudden tone changes within a sustained event. Each detector has its own threshold and can run alongside the other.

## Choosing the settings

Start by exporting `--features` for a representative excerpt. The `band_power` column includes all bins in the selected band. Convert a positive power P to dBFS with `10 log10(P)`. A full-band, steady sine with peak amplitude 0.5 has mean square 0.125, or about −9.03 dBFS. Its spectral peak is about −6.02 dBFS. Power and peak amplitude thresholds therefore have different meanings.

Set `--event-db` above the background of interest. The default is −50 dBFS and the allowed range is −240 through 0 inclusive. Silence is always inactive. For a hop of 80 samples at 16 kHz, each step spans 5 ms. A setting of `--event-gap 3` allows up to three consecutive inactive steps between active frames. A fourth inactive step closes the event. Leading and trailing quiet frames stay outside. A final open event is flushed at EOF. With `--event-min 4`, a group survives only if it contains four or more active frames in total.

## CSV fields

Each accepted interval gets one row. When nothing qualifies, the file contains only the header.

| Columns | Meaning |
| --- | --- |
| `event_id` | One-based order after filtering |
| `first_frame`, `last_frame` | Inclusive indices of the first and last active observations within the selection |
| `active_frames` | Number of qualifying observations, excluding bridged quiet frames |
| `start_sample`, `end_sample_exclusive` | Half-open interval in original per-channel samples |
| `start_s`, `end_s`, `duration_s` | Same interval in seconds. Duration includes bridged gaps and is computed from the integer sample difference |
| `mean_band_power` | Arithmetic mean power of qualifying frames only, in squared full-scale units |
| `peak_frame`, `peak_band_dbfs` | Earliest frame attaining the maximum band power and its level in dBFS |
| `peak_bin`, `peak_hz` | Highest measured amplitude within the band on that frame, lower bin on an exact tie |

The strongest bin may be on a slope at a band edge. It need not be a local maximum or appear in `--peaks`. No sub-bin correction is applied. Reusing a reported peak band level as the threshold includes that observation.

## Labels for audio editors

`--labels FILE` gives one tab-separated line per detected interval, with no header. No detections produce an empty file. Load the **original recording** when importing labels. Times remain absolute if the analysis used a cropped range. Each line gives the start time, exclusive end time, and a short label with its one-based event ID and the strongest bin frequency on the peak-power frame.

```text
3.648500000000	4.333500000000	Event 1 (2250 Hz)
```

The writer divides exact sample indices by the integer sample rate, rounding to 12 fractional digits with ties rounded up. This protects closely spaced late timestamps from floating-point conversion in the writer. An audio editor may round them again. Use the sample columns in `--events` for exact sample positions.

## Numbered marks on charts

Add `--mark-events` with `--plot`, `--waveform` or both. The event detector runs once, whether you request the charts, the CSV, the text labels or any combination. No extra file is needed for the marks.

- The spectrogram uses whole frame cells. It shows exactly the detected observations and their bridged gaps.
- The waveform uses sample intervals. Its origin is the start of the selection and it includes the final waveform tail. A partial tail after a complete analysis window never receives a mark.

Each strip is 1,152 drawing units wide. Green spans mark individual events. Gaps smaller than one drawing unit join neighboring marks into a purple group. The first and last IDs of a group refer to the original event rows. Narrow spans may omit visible numbers. Each rectangle includes a title, the first and last IDs, and half-open `data-start` and `data-end` bounds relative to the chart. The `data-axis` attribute identifies frames or samples. At most 1,152 groups are stored per chart. Grouping affects the display only.

## Timing rule

Let S be the first selected sample, N the Hann window length, H the hop, F the number of frames, and L the number of selected samples. Boundaries are on the original sample grid.

```text
B(0) = S
B(j) = S + jH + ceil((N − H)/2)          for 0 < j < F
B(F) = S + min(L, (F − 1)H + N)
```

For an event spanning frames a through b inclusive, the reported interval is `[B(a), B(b+1))`. Internal boundaries sit halfway between frame centers, rounded up to the next sample if needed. This keeps adjacent intervals disjoint when windows overlap. Unanalyzed partial tails are excluded. The end of a single padded frame is the last real sample plus one.

The detector keeps one in-progress event, regardless of the duration of a recording. It never stores an entire recording or its row history. The inspection plan reports the largest possible event count under alternating active and quiet frames.
