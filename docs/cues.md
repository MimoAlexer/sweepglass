# WAV cue points

Use `--cues FILE` to list numeric markers. An editor may show a marker name, a display order and a time. The selection arguments use the numeric ID in the first CSV column. Zero is a valid ID. IDs need not increase with time. To preview the number of markers and the exact crop before writing files, use `--inspect` with the same selection.

## Table columns

| Column | Meaning |
| --- | --- |
| `cue_id` | Unsigned 32-bit marker identifier |
| `sample` | Absolute sample offset in one channel, counted from zero |
| `time_s` | Absolute sample divided by sample rate |
| `selection_sample` | Sample offset from the beginning of the selected passage |
| `selection_time_s` | Selection offset divided by sample rate |
| `position` | Original `dwPosition` field, which may represent a play order |

Rows follow sample order. Markers sharing a sample are ordered by ID. Both endpoints count for the table, even if the last marker is exactly at the end of the recording. A file with no markers produces a header-only CSV. The JSON fields `input.cue_count` and `csv.cue_rows` count the entire recording and the selected interval respectively.

## Selecting samples

Choose either cue IDs, sample indices or seconds for both bounds. An omitted start means the beginning of the recording and an omitted end means its duration. Missing IDs and empty or reversed sample ranges are errors. The same crop applies to every measurement. To reuse exact bounds in another file sampled at the same rate and with the same timeline, use the absolute sample numbers.

In [the example](../examples/cues.csv), cues 15 and 90 both mark sample 6,144. Cue 0 marks the end of the recording. Selecting 90 to 0 yields audio samples 6,144 through 10,239. The four [selected points](../examples/cue-window.csv) have offsets 0, 0, 2,048 and 4,096. A marker at offset 4,096 can serve as a closing boundary even though the clip contains no audio sample at that index.

## Copying markers

Use `--copy-cues` with one or more WAV exports. The mono and band-filtered outputs share the source crop. The aligned stereo file keeps only the overlap. Its reference channel is always the left member of the selected pair. With a lag of −17 the aligned file begins 17 samples later on that timeline. With +17 it starts at the same sample and ends 17 samples earlier. Both cases remove 17 samples per channel.

Each output retains the IDs of points in its closed marker interval. It subtracts the first retained sample index from the source offset and writes that local value into both `dwPosition` and `dwSampleOffset`. This makes repeated cuts work even when the source had unrelated play-order values. The writer omits ancillary names, descriptions and playlist instructions.

For N copied markers, the appended chunk occupies 12 + 24N bytes. Zero markers produce no chunk. The audio payload itself is unchanged. `--inspect --copy-cues` includes the exact marker count and total size under `audio` and, if available, `aligned_audio`. The filtered version has the mono size. Marker bytes can move an output across the RIFF size limit and trigger RF64.

Run `make cue-interop` with a local FFprobe to check the positions, IDs and sample durations of 15 PCM32 and binary64 exports. FFprobe interprets point markers as chapter starts. Chapter end times can vary between readers.

## Generated markers

Choose one source with `--embed-cues`. The detector runs even if its CSV or chart is omitted. Other requested measurements still use the same original signal. Existing input markers remain available for selecting a passage and for `--cues`. Only one marker table can go into an exported WAV, so choose either generated points or `--copy-cues`.

| Mode | Position | ID |
| --- | --- | --- |
| `onsets` | Center of the chosen flux frame, its `start_sample` plus half the window length | Row number from one in the [onsets table](flux.md) |
| `events` | First sample in the [activity interval](events.md) | `event_id` |
| `notes` | First sample in the [accepted note](pitch.md) | `note_id` |
| `errors` | First sample above tolerance in a [difference range](comparison.md#error-ranges) | `range_id` |
| `error-peaks` | Sample with the largest absolute difference within a range | `range_id` |

For error detections, select a `--reference` and use the [same tolerance and gap](comparison.md#error-ranges) as the interval table. Each marker uses the primary input timeline in both mono and stereo files. In a stereo comparison WAV this refers to the input on the right. The source readings determine the position before any gain or sample conversion is applied. The earliest exact maximum wins a tie.

For interval detections, use the CSV to recover the interval end. A generated marker records a single time point. The marker positions follow the measured samples, with the same uncertainty as the detector. A spectral attack can fall just ahead of the true change when a window sees some of the next tone.

IDs are assigned before clipping for channel alignment. Offsets are relative to each file's left or mono timeline. If alignment removes the first detection, the first remaining marker can have ID 2. Points exactly at the end are retained. When no points remain the output omits the cue chunk. The writer rejects a clip with more than 65,536 retained points, a local offset above 4,294,967,295 or an ID outside the positive 32-bit range. A shorter selection reduces these values.

With `--inspect --embed-cues`, the number of detections is unknown. The `audio`, `float_audio`, `aligned_audio` and comparison WAV plans, where applicable, give `cue_source`, `cue_count_upper_bound` and `file_bytes_upper_bound`. The exact `cue_count` and `file_bytes` fields are null. The upper bounds apply to a successful export. The planner caps each prospective table at 65,536 entries, even if the detector could report more. `fits_limits` covers container size and byte rate. It cannot predict detection overflow.

The writer chooses RIFF or RF64 from the upper bound before streaming PCM. At the 4 GiB transition this can leave a small enough file for RIFF in a valid RF64 container. It appends the actual markers and patches the staged header with the true size before publishing. It buffers at most two detection lists, one shared by outputs on the primary timeline and one for the aligned output.

## Chart positions

`--mark-cues` adds a separate row to `--plot` or `--waveform`. The row always reads the input WAV. To compare generated detections with a reanalysis, open the exported file in a second command. Event and onset markers can use their own rows on both charts. No source marker changes the measurements.

On a waveform or a single-frame plot the horizontal fraction is the local sample offset divided by the selection length. On a multi-frame spectrogram a marker at the center of frame j lies at (j + ½) / frames. A cue between two centers keeps its fractional position. The formula uses the actual window length even if the FFT is padded. These coordinates remain independent of the image size caps.

Markers outside the span of the frame cells move to the nearest plot edge. The header counts those points. Use the waveform for uncompressed timing at the beginning and end of a selection. Both charts combine nearby points in 192 display columns. Each group sits at its first marker. A pair can show both IDs. Larger groups show their count. Labels are omitted where they would overlap. For exact offsets and every ID, open the [cue table](../examples/cues.csv).

## File support

The RIFF or RF64 file can contain one `cue ` chunk before or after the data. Each record must point at the single direct `data` chunk with zero block and chunk starts. Sweepglass uses the per-channel sample offset for time. Nested wave lists, playlists and text from `LIST/adtl` are outside this reader's scope.

The table is limited to 65,536 unique IDs. The payload must have exactly 4 + 24 × count bytes. Duplicate IDs, out-of-range offsets, truncated records and unsupported references are errors when inspecting the file or requesting cue processing. Other exports may skip cue payloads while still validating RIFF chunk boundaries. Cue-only CSV export and inspection skip PCM decoding. RF64 can store more than 2³² samples per channel, but standard cue offsets remain 32-bit.
