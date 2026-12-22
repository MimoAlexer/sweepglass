# Pitch, melody, distortion and tracks

[Quick start](../README.md) · [Export index](exports.md) · [Options](options.md) · [Verification](verification.md)

Run the commands from the extracted project directory. Choose new filenames for repeated runs or use `--force` to replace existing regular outputs.

- [Measure pitch classes](#measure-pitch-classes)
- [Check major and minor triads](#check-major-and-minor-triads)
- [Export chord intervals](#export-chord-intervals)
- [Estimate the pitch of a single note](#estimate-the-pitch-of-a-single-note)
- [Group a melody into notes](#group-a-melody-into-notes)
- [Export a melody as MIDI](#export-a-melody-as-midi)
- [Measure harmonic distortion](#measure-harmonic-distortion)
- [Follow two moving tones](#follow-two-moving-tones)

## Measure pitch classes

When several notes sound together, inspect the energy of each note name across octaves. The [four-second example](../examples/chords.wav) plays C major, G major, A minor and F major with a short rest after each.

```sh
./sweepglass examples/chords.wav --fft 4096 --window 2048 --hop 512 \
  --min-hz 100 --max-hz 1100 --chroma chroma.csv
```

See the [labeled chromagram](display-guide.md#see-notes-across-octaves) for a visual comparison.

In the [table](../examples/chroma.csv), the strongest three classes in frame 4 are C, E and G. At 0.375 s C holds 44.93% of the selected power. At 0.875 s there is a rest, so `dominant` and `share` are both empty.

Each positive-frequency bin contributes its Hann-corrected mean square to two neighboring semitones. For frequency f, take `p = 69 + 12 × log2(f / A4)`. If p is 61.25, give 75% to C♯ and 25% to D. Octaves fold together. Use `--a4-hz` to retune the reference from 440 Hz. The twelve numeric columns use `C_sharp` and similar names, while `dominant` uses short labels such as `C#`. An exact tie goes to the first column in C-through-B order.

`power` sums the twelve **linear mean squares**. `share` is the strongest class divided by that total. The calculation includes a selected Nyquist bin and skips the DC bin. A constant offset can still leak into positive bins through the Hann window. Use `--min-hz` to exclude low-frequency rumble. Silence in the selected bins gives zero powers. For quiet sounds, examine the total before interpreting a high share.

Harmonics can contribute to other pitch classes, and lower pitches often need longer windows to separate adjacent notes. The strongest class can be a loud upper note of a chord. For one melody at a time, the next section estimates the fundamental and octave.

## Check major and minor triads

```sh
./sweepglass examples/chords.wav --fft 4096 --window 2048 --hop 512 \
  --min-hz 100 --max-hz 1100 --triads triads.csv
```

The [frame scores](../examples/triads.csv) at 0.375, 1.375, 2.375 and 3.375 seconds identify C, G, Am and F. At 0.875 s the file is silent, and the label is blank.

The classifier compares the same pitch-class powers against all 12 possible roots, each with a major third (4 semitones) or minor third (3) and a perfect fifth (7). It does not use octave or bass position. The highest-scoring set must pass all four checks.

| Column | Test |
| --- | --- |
| `power` | Total exceeds zero and reaches `--triad-db`, by default −50 dBFS |
| `coverage` | The three classes contribute at least 70% of all pitch-class power |
| `margin` | Their combined share beats the next best set by at least 8 percentage points |
| `weakest` | Every member contributes at least 10% of the total |

If any check fails, `detected` is 0 and `root`, `quality` and `chord` are empty. The three scores still describe the best available match, with zeros for silence. A close contest can indicate a transition or extra notes. Lowering `--triad-db` only changes the level check.

These rules are intended for clear major and minor triads. They can miss a quiet third, and harmonics or extended chords can also resemble a triad. Compare the [chromagram](display-guide.md#see-notes-across-octaves) or adjust `--a4-hz` and the frequency range to suit the instrument.

## Export chord intervals

```sh
./sweepglass examples/chords.wav --fft 4096 --window 2048 --hop 512 \
  --min-hz 100 --max-hz 1100 --chords chords.csv --chord-labels chords.txt
```

The [interval table](../examples/chords.csv) and [editor labels](../examples/chords.txt) both cover C, G, Am and F. Load the labels on the original recording. Crop selections keep their original time coordinates. Each recorded interval begins before the center of the first matched frame and ends after the center of the last, using midpoints between neighboring frames, the first frame start and the last analyzed sample boundary. Any incomplete tail omitted from the analysis also stays outside the reported spans. For example, the first C ends at sample 6,400 (0.78125 seconds), just inside the following rest.

A chord needs two accepted frames by default. Set `--chord-min 1` to keep a single detection or raise the minimum to suppress short changes. `--chord-gap 1` can join two identical chords across one rejected frame. A different accepted chord always starts a new run, even if that run is eventually too short to export.

`first_frame` and `last_frame` are inclusive. `end_sample_exclusive` is the first sample outside the interval. `detected_frames` and the mean match scores only count accepted observations. Bridged missing frames extend the time span without adding evidence. For score details, request `--triads` in the same command.

## Estimate the pitch of a single note

```sh
./sweepglass examples/notes.wav --fft 2048 --hop 2048 --pitch notes.csv \
  --pitch-low 80 --pitch-high 600 --top 1 --peaks note-peaks.csv
```

The [note example](../examples/notes.wav) begins with a 220 Hz fundamental whose second harmonic is louder. In the first two frames the strongest peak is 440 Hz, while the repeated waveform gives a pitch of 220 Hz (A3). A silent frame follows. The last two frames contain C♯4 tuned 17 cents sharp. See the [pitch CSV](../examples/notes.csv).

Pitch uses the same frame grid and channel selection as the spectrogram. It estimates the repetition period of an unwindowed, mean-centered signal. It is independent of the peak threshold, ranking and selected FFT band. The reported `clarity` measures periodicity on a scale from 0 to 1. It is not a probability. Padded, silent and rejected frames retain `frame,start_sample,time_s` and leave `pitch_hz,clarity,note,cents` blank.

Use a window long enough to contain at least two periods of the lowest note. The allowed range is `2 × rate / window ≤ pitch-low < pitch-high ≤ rate / 4`. The nearest note uses equal temperament. Set the reference with `--a4-hz` (default 440 Hz). Positive cents indicate a sharp note. This estimator assumes one pitched source. Chords, a very weak fundamental, strong noise and rapidly changing notes can produce octave errors or empty rows. Start with at least 512 samples when practical.

Frames below −100 dBFS AC RMS are left blank. The detector uses a normalized square difference function computed from linear autocorrelation. It chooses the earliest period whose score reaches 97% of the best candidate, then checks the chosen period against the pitch range and clarity threshold. An out-of-range tone therefore stays blank even if a multiple of its period would have passed. See [the pitch method and tests](pitch.md).

## Group a melody into notes

```sh
./sweepglass examples/melody.wav --fft 2048 --hop 2048 --pitch-low 100 --pitch-high 600 \
  --a4-hz 442 --pitch melody-pitch.csv --note-min 2 --note-gap 1 \
  --notes melody.csv --note-labels melody.txt
```

The [melody](../examples/melody.wav) uses A4 at 442 Hz. The [pitch table](../examples/melody-pitch.csv) has 19 frames. The [note table](../examples/melody.csv) joins A3 across a single silent frame. A brief F4 lasts only one observation, so it falls below the two-frame minimum. The [editor labels](../examples/melody.txt) contain four timed intervals.

| Note | Interval | Voiced frames | Mean tuning error |
| --- | --- | ---: | ---: |
| A3 | 0.000–0.750 s | 5 | −0.24 cents |
| C4 | 0.750–1.125 s | 3 | −7.14 cents |
| E4 | 1.250–1.750 s | 4 | +11.76 cents |
| G4 | 2.000–2.375 s | 3 | +0.98 cents |

A different detected note always splits a group. The gap setting bridges only missing pitches. Use [the timing and tuning guide](pitch.md#grouping-observations-into-notes) to adjust the minimum duration and interpret small tuning offsets.

## Export a melody as MIDI

```sh
./sweepglass examples/melody.wav --fft 2048 --hop 2048 --pitch-low 100 --pitch-high 600 \
  --a4-hz 442 --note-min 2 --note-gap 1 --midi melody.mid --midi-bpm 120
```

Open the [MIDI file](../examples/melody.mid) in a sequencer. The four notes use keys 57, 60, 64 and 67. Two rests and the original 2.375-second duration are preserved. The tempo option sets the beat grid while keeping the detected timing in seconds. It does not estimate tempo or quantize attacks to musical beats.

MIDI begins at the start of the selection. The CSV and editor labels keep original source times. Each accepted note uses one key and fixed velocity. A custom A4 changes the key assignment, while playback tuning belongs to the receiving instrument. See [MIDI timing and export limits](pitch.md#midi-timing).

## Measure harmonic distortion

```sh
./sweepglass examples/distortion.wav --fft 4096 --hop 4096 --fundamental-hz 997.3 \
  --harmonic-count 5 --harmonics harmonics.csv
./sweepglass examples/distortion.wav --fft 4096 --hop 4096 --fundamental-hz 1000 \
  --harmonics mistuned.csv
```

The [24-bit fixture](../examples/distortion.wav) contains three 4,096-sample windows. The first has a 997.3 Hz test tone at peak amplitude 0.5 and two harmonics at 0.004 and 0.003. Their combined amplitude is 0.005, giving 1% total harmonic distortion (THD). The second window adds an unrelated 12 kHz tone. In the third the harmonic amplitudes are ten times smaller.

| Frame | [Measured THD](../examples/harmonics.csv) | RMS left after the fit |
| ---: | ---: | ---: |
| 0 | 1.0000% | 0.0000000343 |
| 1 | 0.99999% | 0.007071 |
| 2 | 0.1000% | 0.0000000341 |

The extra 12 kHz tone appears mainly in the residual. The [second run](../examples/mistuned.csv) deliberately assumes 1,000 Hz. On frame 0 the residual rises to 0.14248 and the apparent THD falls to 0.7132%. Check the actual source frequency before interpreting distortion. The [fitting guide](harmonics.md) explains the requirements for window length, harmonic order and reference level.

## Follow two moving tones

```sh
./sweepglass examples/calls.wav --fft 512 --hop 128 --start-s 1.15 --end-s 3.35 \
  --top 2 --floor-db -35 --track-step 2 --track-gap 4 --tracks tracks.csv \
  --plot trajectory.svg --overlay-tracks 2
```

![A rising orange path and a falling cyan path identify the measured chirps](../examples/trajectory.svg)

The two chirps cross at about 2.32 seconds. In this example, track 1 rises from 906.25 Hz to 6,625 Hz. Track 2 falls from 6,281.25 Hz to 1,937.5 Hz. Both span 272 analysis frames, with brief gaps where the window cannot separate the tones. The demo checks each observed point against the frequency formula that generated its chirp.

Use `--overlay-tracks N` with `--plot` to draw up to six prominent tracks. The legend matches the CSV IDs. A break in the line marks a missing measurement. Tracks need at least three visible hits and are ranked by the number of hits times their RMS amplitude. The CSV is optional and retains every observation. Even when an image is reduced, the vector overlay follows the original time and frequency axes. The PNG always contains the raw spectrogram alone.

Each track row starts with the measured peak columns through `rank`. The additional columns let you reconstruct a trajectory.

| Field | How to use it |
| --- | --- |
| `track_id` | Group rows from the same inferred tone. IDs start at 1 and are never reused in a run. |
| `point` | One-based observation count within that track. |
| `gap` | Number of missed frames immediately before the observation. Missing points are never synthesized. |
| `track_hz`, `track_amplitude` | Coordinates used for linking. See `source` for their origin. |
| `source` | `estimated` when the three-bin fit passes, otherwise `bin`. |

`--top` and `--floor-db` control which peaks are considered. Tracking uses up to 32 per frame. The peak table is unchanged when tracking is enabled. The tracker always attempts the optional fit internally. `--refine` controls only the extra fields in `--peaks`.

The tracker fits a straight line to up to 16 recent observations, favors established trajectories over short transients, and solves a one-to-one assignment for each frame with the Hungarian algorithm. A track can start when no plausible predecessor exists. `--track-step` limits the change in bins per elapsed hop. To convert a maximum slope in Hz/s to bins per hop, multiply by `hop × fft / rate²`. Allow at least one bin per hop for slowly moving tones when integer-bin rounding can occur. `--track-gap` controls how long an unmatched track stays available.

Tracking is an inference. An unresolved crossing can merge peaks, swap identities or break a track. Long FFT windows can smear a fast chirp across several bins and create extra maxima. For fast sweeps, try a shorter window and a hop that keeps the change within your step limit. Set the floor above weak sidelobes where practical. See the [tracking method and parameter sweep](tracking.md) for the cost model and measured limitations.
