# Pitch estimation

Pitch describes how often the waveform repeats. Its strongest sinusoidal component can be a harmonic above the fundamental. The bundled `notes.wav` separates the two measurements, with a louder second harmonic followed by silence and then an intentionally sharp note. Run `make demo` and compare `demo-output/notes.csv` with `demo-output/note-peaks.csv`.

## From samples to period

The detector uses the unwindowed time samples for each complete frame. The Hann taper used for the spectrum would change the relative levels of repeated cycles. Only frames missing real input samples stay blank for insufficient length. In the formulas below, N denotes the number of time samples set by `--window`. Zero-padding the separate spectrum never changes the pitch estimate.

1. Remove the mean. Reject frames with AC RMS below 0.00001 (−100 dBFS). A constant DC component alone cannot produce a note.
2. Compute the linear autocorrelation by padding N centered samples to the smallest power of two at least 2N, taking a complex FFT, squaring magnitudes and applying an inverse FFT. For lag k, the normalized square difference function is

   ```text
   NSDF[k] = 2 Σ x[i] x[i+k] / Σ (x[i]² + x[i+k]²),  0 ≤ i < N-k
   ```

   The denominator comes from prefix sums. A zero denominator gives zero. A lag-one value below −0.5 rejects strong one-sample anticorrelation that could alias to a longer apparent period.
3. Ignore the positive lobe containing lag zero. For each subsequent positive lobe up to lag N/2, find the highest point. Require a local maximum even at the N/2 boundary.
4. Use three values around that peak to fit a cosine plus a constant. The angle is estimated from NSDF[1]. Use a quadratic near degenerate angles and leave exact repeats at integer lags. Limit the correction to half a sample.
5. Among peaks reaching 97% of the best interpolated height, select the earliest period. Only then apply `--pitch-threshold` and the inclusive Hz bounds. Rejecting a high-pitched note therefore does not redirect it to a lower octave.
6. Divide the sample rate by the selected period. The nearest note uses 12 equal semitones per octave, with `--a4-hz` defaulting to 440 Hz. The signed cents offset is measured from the nearest note, with 100 cents per semitone.

Time cost is O(N log N) per frame, with O(N) reusable workspace. A pitch-only request skips the separate spectrogram transform.

## Grouping observations into notes

`--notes` and `--note-labels` each run the same detector as `--pitch`. Combine them to reuse each observation. Changing `--a4-hz` affects note names, cents and grouping. The measured physical frequency and clarity stay the same.

```text
position = 69 + 12 × log₂(pitch_hz / a4_hz)
semitone = floor(position + 0.5)
cents    = 100 × (position − semitone)
```

Exactly halfway pitches round upward. Middle C is 60, A4 is 69, and C♯4 is written `C#4`. Semitone indices extend above 127 and below 0 if needed. The [worked example](music-guide.md#group-a-melody-into-notes) uses 442 Hz so A3 is 221 Hz.

Repeated observations of the same semitone form a note. Set `--note-gap` to join the same semitone across up to that many **consecutive missing pitches**. Leading and trailing gaps stay outside. Any different voiced semitone closes the current group, even if the new group is later dropped for being too short. Only voiced observations count toward `--note-min`. Choose 1 to keep single observations. For a hop of 10 ms, a minimum of 4 requires four voiced observations, spanning at least 30 ms between the first and last centers.

| Fields | Interpretation |
| --- | --- |
| `note_id`, `note`, `semitone` | One-based order after filtering, sharp-spelled name and integer index |
| `first_frame`, `last_frame`, `voiced_frames` | Inclusive endpoint frames within the selection and number of contributing pitches |
| `start_sample`, `end_sample_exclusive` | Half-open range on the source sample grid, using [the frame boundary rule](events.md#timing-rule) |
| `start_s`, `end_s`, `duration_s` | Absolute endpoint times and duration in seconds, including bridged gaps |
| `geometric_hz`, `mean_cents`, `mean_clarity` | Geometric mean pitch and arithmetic means of cents and clarity, using only voiced observations |

For editor labels, each line gives the absolute start, end and text such as `Note 2 (C4)` separated by tabs. Times are rounded to 12 decimal places from the integer sample coordinates. With no accepted notes, the label file is empty and the CSV contains just its header. Inspection gives `csv.note_rows_upper_bound` as the frame count divided by the minimum, rounded down.

The detector keeps a running summary of one note. There is no fixed cap on its duration. A singer with wide vibrato may cross a semitone boundary repeatedly. Watch the cents column before interpreting a series of short intervals as separate notes.

## MIDI timing

Use `--midi FILE` alone or with `--notes`, `--note-labels` and `--pitch`. All four share the same pitch and grouping settings. [The example melody](music-guide.md#export-a-melody-as-midi) demonstrates a 442 Hz tuning reference and a one-frame gap.

The type 0 Standard MIDI File contains one track at 960 pulses per quarter note. A tempo event sets a constant beat grid. Channel 1 carries explicit note-on messages at velocity 96 and note-off messages at velocity 0. There is no program change, pitch bend or embedded sound. The file therefore plays with the sound and tuning of the chosen instrument.

For sample position s **relative to the selected start**, sample rate R and requested BPM B, the writer uses

```text
microseconds_per_quarter = round(60,000,000 / B)
tick(s) = round(s × 960,000,000 / (R × microseconds_per_quarter))
```

Both operations round halfway cases upward. Each absolute boundary is converted independently before subtracting consecutive ticks. This avoids accumulating small duration errors over long melodies. Adjacent notes at the same tick send the previous release first. The end-of-track event marks the full selection duration, including trailing silence and any partial window tail.

Keys outside 0 through 127 and notes that round to zero ticks are skipped. The completion message gives the skipped count. The other exports keep those observations. Increase the beat grid within its supported range or choose longer analysis frames if very brief notes collapse. A silent selection still has a tempo and a timed end event.

The writer streams directly into a staged file. Empty text events extend waits longer than a single 28-bit delta can hold. The four-byte track length is filled in after the end event, with the same publication checks as other exports. A track larger than 4,294,967,295 bytes cannot be saved. Select a shorter excerpt if needed.

Run `make midi-interop` with JDK 11 or newer to check a second reader. On the reference system OpenJDK 21 read the expected four notes at 20, 120, 137 and 300 BPM. The decoded durations were 2.375000 s, 2.375000 s, 2.374998 s and 2.375000 s. Java is optional and the core test suite uses its own byte parser.

## Checks and limitations

The native tests compare the detector with direct time-domain sums over noisy frames and verify the two permitted end frequencies at every supported FFT size. The CLI tests use quantized WAV fixtures and include silence, DC, a louder overtone, a detuned note, padding and frequency filtering. In an additional sweep of 300 generated tones at sample rates from 8 to 96 kHz, the maximum absolute error was 0.077 cents. This figure describes clean synthetic input only.

Use a window covering several cycles of the lowest expected note. Very short windows can miss notes close to the allowed pitch limits. Overlapping notes, inharmonic sounds and pronounced overtones can yield misleading periods. For example, a 220 Hz fundamental at amplitude 0.07 against a 440 Hz component at 0.6 can be reported an octave high. The clarity score measures repetition, so even an incorrect octave can have a high score.
