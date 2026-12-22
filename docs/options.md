# Options

[Quick start](../README.md) · [Export index](exports.md) · [Verification](verification.md)

Choose file outputs, a `--summary`, or a comparison with `--check-error`. Use `--inspect` for a read-only plan. Paths that start with a dash can be prefixed with `./`. A standalone `--` ends option parsing before the input path.

| Option | Default | Meaning |
| --- | --- | --- |
| `--summary-file FILE` | off | Save the same measurement JSON to a staged file |
| `--batch DIR` | off | Analyze [a directory of recordings](batch-guide.md) with `{name}` or `{stem}` output filenames |
| `--batch-report FILE` | off | Save one [JSON batch report](batch-guide.md#read-one-batch-report) with status and counts |
| `--fail-fast` | off | Stop a batch at the first nonzero file status |
| `--summary` | off | JSON of signal levels, band power and aggregate peaks on stdout, also available for [a batch](batch-guide.md#check-a-collection-without-writing-files) |
| `--allow-float` | off | Accept normalized IEEE float32 and float64 in all input and reference files |
| `--inspect` | off | Read-only JSON describing each input, frame grid and export sizes |
| `--png FILE` | off | RGB spectrogram with a linear frequency axis by default |
| `--plot FILE` | off | Labeled SVG with an embedded spectrogram and amplitude scale |
| `--peaks FILE` | off | Ranked local maxima above the inclusive threshold |
| `--tracks FILE` | off | Observed peaks with inferred track IDs and gap counts |
| `--overlay-tracks N` | off | Overlay up to 1–6 prominent tracks on the labeled SVG |
| `--track-step BINS` | 4 | Maximum change per hop, from 0.01 to 32768 bins |
| `--track-gap N` | 2 | Maximum missed frames to bridge, from 0 through 12 |
| `--embed-cues MODE` | off | Mark `onsets`, `events`, `notes`, `errors` or `error-peaks` in each output WAV |
| `--mark-cues` | off | Show input WAV markers on `--plot`, `--mel-plot`, `--chroma-plot` or `--waveform` |
| `--copy-cues` | off | Carry numeric WAV markers into each clip, relative to its first sample |
| `--normalized-audio FILE` | off | Apply `--target-lufs` and peak ceiling to signal, pair or entire program in a binary64 WAV |
| `--float-audio FILE` | off | Complete selected signal as a mono IEEE binary64 WAV |
| `--audio FILE` | off | Complete selected signal as a mono PCM32 WAV at the source rate |
| `--aligned-audio FILE` | off | Stereo PCM32 WAV containing only the overlapping samples after correction |
| `--lag-samples N` | 0 | Right-channel lag to compensate, −32768 to +32768 samples |
| `--invert-right` | off | Reverse right-channel polarity only in the aligned copy |
| `--noise-file FILE` | input | Separate reference WAV at the input sample rate |
| `--noise-channel CH` | mix | Select an external reference channel, speaker, mid or side |
| `--noise-range A:B` | off | Learn from samples A to B, excluding B. Requires a complete window |
| `--noise-profile FILE` | off | CSV of estimated power and RMS per selected reference bin |
| `--noise-estimator MODE` | mean | Average all frames or use `robust` for a block median |
| `--reduction-db DB` | 18 | Maximum retained-bin attenuation, 0 through 120 dB |
| `--noise-factor X` | 1 | Subtract X times the reference power, from 0 to 100 |
| `--residual-audio FILE` | off | Mono PCM32 original minus filtered signal after gain and rounding |
| `--band-audio FILE` | off | Reconstruct selected bins with Hann overlap-add into a mono PCM32 WAV |
| `--band-gain-db DB` | 0 | Attenuate only the reconstructed audio before encoding, −120 through 0 dB |
| `--waveform FILE` | off | Standalone SVG of signed sample ranges, means and RMS, with elapsed time |
| `--envelope FILE` | off | CSV of exact column boundaries, signed extrema, locations, means and RMS |
| `--columns N` | 1152 | Waveform and envelope columns or loudness time buckets, from 1 to 16384 |
| `--true-peaks FILE` | off | Sample peaks and 4× interpolated peak estimates for every stored channel |
| `--channel-stats FILE` | off | Per-channel DC, RMS, peak, crest factor, silence and digital limits |
| `--reference FILE` | off | Independent WAV for comparison at the input rate |
| `--reference-channel CH` | mix | Channel, speaker, mix or stereo mid/side in the reference WAV |
| `--reference-start N` | input start index | Zero-based sample aligned with the first selected input sample |
| `--pair-audio FILE` | off | Stereo binary64 WAV with reference left and input right |
| `--difference-audio FILE` | off | Mono binary64 WAV of (input − reference) / 2 |
| `--compare-summary FILE` | off | JSON statistics over every selected pair of samples |
| `--mark-errors` | off | Draw difference ranges below a waveform or spectrogram SVG |
| `--error-ranges FILE` | off | CSV with both sample timelines and each interval's largest error |
| `--error-labels FILE` | off | Tab-separated intervals on the input timeline |
| `--error-limit X` | 0 | Absolute tolerance for reports, 0 to 2, without changing the exit code |
| `--error-gap N` | 0 | Merge across up to N good samples, 0 to 4,294,967,295 |
| `--check-error X` | off | Exit 3 if an absolute sample difference exceeds X, from 0 through 2 |
| `--compare-frames FILE` | off | Full-band levels, differences and estimated delay against a reference WAV |
| `--compare FILE` | off | Welch densities, change, coherence and phase against the reference |
| `--coherence FILE` | off | Two-channel Welch densities, cross-spectrum, squared coherence and phase by bin |
| `--delay FILE` | off | Right-channel delay, signed score and runner-up for every stereo frame |
| `--max-lag N` | min(64, window / 2) | Search radius in samples for `--delay` and `--compare-frames`, 1 through half a window |
| `--stereo FILE` | off | Two-channel RMS levels, correlation and side power fraction for every frame |
| `--harmonics FILE` | off | Per-frame harmonic fit and THD for a known test tone |
| `--fundamental-hz F` | required for harmonic fit | Known fundamental frequency in Hz |
| `--harmonic-count H` | 5 | Orders including the fundamental, from 2 to 16 |
| `--chroma-png FILE` | off | Twelve-row pitch-class image, with C at the bottom |
| `--chroma-plot FILE` | off | SVG chromagram with class names, A4 tuning and optional annotations |
| `--chords FILE` | off | Major and minor chord intervals with average scores |
| `--chord-labels FILE` | off | Tab-separated chord intervals for an editor |
| `--chord-min N` | 2 | Minimum accepted frames per interval, from 1 through 4,294,967,295 |
| `--chord-gap N` | 0 | Bridge up to this many rejected frames between matching chords, from 0 through 65,535 |
| `--triads FILE` | off | Major and minor chord labels with three match scores per frame |
| `--triad-db DB` | −50 | Minimum total pitch-class power, from −240 through 0 dBFS |
| `--chroma FILE` | off | Twelve pitch-class powers, total, strongest class and its share per frame |
| `--pitch FILE` | off | Estimated monophonic pitch, clarity, nearest note and cents for every frame |
| `--a4-hz HZ` | 440 | Positive reference for note names and cents |
| `--notes FILE` | off | CSV of note intervals, mean tuning, clarity and geometric mean pitch |
| `--midi FILE` | off | One-track MIDI file using the note intervals |
| `--midi-bpm N` | 120 | Beat grid in integer beats per minute, 20 through 300 |
| `--note-labels FILE` | off | Tab-separated note intervals on the original timeline |
| `--note-min N` | 2 | Minimum voiced frames per note, from 1 through 4,294,967,295 |
| `--note-gap N` | 0 | Bridge up to N missing pitch observations, from 0 through 65,535 |
| `--pitch-low HZ` | 2 × rate / window | Lowest accepted pitch |
| `--pitch-high HZ` | rate / 4 | Highest accepted pitch |
| `--pitch-threshold X` | 0.8 | Minimum periodicity score, 0 to 1 |
| `--flux FILE` | off | CSV of rising, falling and total change between successive spectra |
| `--onsets FILE` | off | CSV of local maxima in rising spectral flux |
| `--onset-labels FILE` | off | Tab-separated point labels with the time, onset ID and frequency |
| `--mark-onsets` | off | Show attacks under each waveform or spectrogram SVG |
| `--onset-db DB` | −30 | Inclusive rise threshold in dBFS, from −240 through 0 |
| `--onset-radius K` | 2 | Compare K frames on each side of an onset, from 0 through 4,096 |
| `--events FILE` | off | CSV intervals of selected-band activity |
| `--labels FILE` | off | Tab-separated start and end times in seconds, event ID and peak frequency |
| `--mark-events` | off | Show detected intervals under each waveform or spectrogram SVG |
| `--event-db DB` | −50 | Minimum band power in dBFS, from −240 through 0 |
| `--event-gap N` | 0 | Merge across up to N consecutive quiet frames, from 0 through 65,535 |
| `--event-min N` | 1 | Minimum active frames, from 1 through 4,294,967,295 |
| `--features FILE` | off | Levels and spectral descriptors for each analysis frame |
| `--mel-png FILE` | off | RGB Mel spectrogram of band RMS in dBFS |
| `--mel-plot FILE` | off | SVG with Mel filter center frequencies, levels and optional annotations |
| `--mel FILE` | off | Triangular Mel filter powers and RMS per band per frame |
| `--features-npz FILE` | off | Compressed array of Mel powers, MFCCs and differences with axes and settings |
| `--mfcc FILE` | off | One frame per row of Mel-frequency cepstral coefficients, starting with c0 |
| `--mfcc-deltas FILE` | off | One row per frame with MFCC slopes and accelerations |
| `--delta-radius N` | 2 | Regression radius in frames from 1 through 16 |
| `--mfcc-count N` | min(13, bands) | Coefficient count from 1 through the Mel filter count |
| `--mfcc-floor-db DB` | −100 | Power floor before the natural logarithm, from −240 through 0 dB |
| `--mel-bands N` | 40 | Filter count from 1 through 256 |
| `--bands FILE` | off | Fractional octave power, RMS and maximum frame power per occupied band |
| `--band-plot FILE` | off | SVG bar chart of average and strongest frame power by band |
| `--bands-per-octave D` | 3 | Groups per octave, one of 1, 3, 6, 12, 24 |
| `--loudness-mode MODE` | signal | Measure the selected `signal`, ordered `pair` or speaker-weighted `program` |
| `--loudness FILE` | off | Integrated loudness and maximum levels as JSON |
| `--target-lufs X` | off | Compute gain for a target from −70 to 0 LUFS in the loudness report |
| `--ceiling-dbtp DB` | −1 | Constrain that gain by the estimated peak, from −30 through 0 dBTP |
| `--loudness-range` | off | Add a gated 10th to 95th percentile range to `--loudness` or inspect allocation |
| `--loudness-plot FILE` | off | Standalone SVG with momentary, short-term, integrated and gate levels |
| `--loudness-history FILE` | off | CSV of momentary and short-term loudness every 100 ms |
| `--psd FILE` | off | One-sided Welch power density and maximum measured amplitude per bin |
| `--npz FILE` | off | Compressed complex spectrum with sample, time, bin and frequency axes and JSON settings |
| `--matrix FILE` | off | Frame-by-bin NPY array of linear amplitudes in float64 |
| `--complex-matrix FILE` | off | Frame-by-bin NPY array of normalized complex128 coefficients |
| `--spectrum FILE` | off | Every bin for every frame, including silence |
| `--fft N` | 2048 | Power of two 16 through 65536 or `auto` for the smallest transform containing the explicit window |
| `--window-ms MS` | off | Duration rounded to the nearest even sample count, exclusive with `--window` |
| `--hop-ms MS` | off | Duration rounded to the nearest sample, exclusive with `--hop` |
| `--window M` | FFT | Periodic Hann length in samples, any even count from 16 to the transform length |
| `--hop H` | floor(window / 4) | Step in samples, from 1 to the window length, at most half the length for band audio |
| `--pair LEFT,RIGHT` | 1,2 on stereo input | Ordered channel numbers or declared speaker names for stereo outputs and mid/side |
| `--channel MODE` | mix | Arithmetic mean (`mix`), channel number from 1, declared speaker name, or stereo `mid` or `side` |
| `--start-s SEC`, `--end-s SEC` | full duration | First included instant and first excluded instant, in seconds |
| `--cues FILE` | off | CSV of numeric WAV markers including both boundaries |
| `--start-cue ID`, `--end-cue ID` | full duration | Select by WAV cue ID, from 0 through 4,294,967,295 |
| `--start-sample N`, `--end-sample N` | full duration | Exact sample-frame bounds in place of seconds |
| `--min-hz HZ`, `--max-hz HZ` | DC to Nyquist | Inclusive frequency range for spectral outputs, statistics and band audio |
| `--top N` | 5 | Maximum peaks per frame, from 1 to 32769, up to 32 with tracking |
| `--reassign` | off | Append within-frame offset, absolute time and frequency to peaks or spectrum |
| `--phase` | off | Append phase in radians and a frequency estimate across adjacent frames to peaks or spectrum |
| `--prominence-db DB` | off | Report prominence and require at least this many dB, from 0 to 240 |
| `--peak-spacing-hz HZ` | 0 | Minimum separation of accepted bin centers, 0 through Nyquist |
| `--refine` | off | Append sub-bin estimates to `--peaks` where the shape supports them |
| `--floor-db DB` | −90 | Peak and reassignment threshold and default display floor, −240 ≤ DB < 0 |
| `--display-floor-db DB` | same as `--floor-db` | Minimum display level for a spectrogram or band chart |
| `--ceiling-db DB` | 0 | Maximum display level in dBFS, above the display floor and at most 0 |
| `--reassign-image` | off | Reassign the spectrogram in time and frequency |
| `--log-frequency` | off | Space positive bins logarithmically for PNG and SVG |
| `--max-width N` | full | Upper bound of 1 to 1,048,576 PNG columns |
| `--max-height N` | full | Upper bound of 1 to 32,769 PNG rows |
| `--force` | off | Replace existing regular output files |
| `--quiet` | off | Suppress normal completion and comparison messages |
| `--help [TOPIC]`, `-h` | all | List the options or show a [topic with a working example](../README.md#find-a-command-offline) |
| `--find WORDS` | | Search the [option list](../README.md#find-a-command-offline) without opening a recording |
| `--version` | | Print version and exit |

| Exit | Meaning |
| ---: | --- |
| 0 | Completed, with any requested `--check-error` tolerance met |
| 1 | File, processing or resource error, with details on stderr |
| 2 | Invalid usage, with details on stderr |
| 3 | Completed with the `--check-error` tolerance exceeded. Reports were still exported. |

Parent directories must exist. By default an existing output is an error. Symlink destinations, aliases of any input or reference, and duplicate outputs are refused even with `--force`. Each export is staged in its destination directory. All files are closed and the original destinations are checked for changes before any output is published. A file that did not exist at preflight is created by a hard link without replacement, even under `--force`. The filesystem must support hard links for this operation. Only regular files present at preflight may be replaced.

Press Ctrl+C to cancel a running export. A SIGINT or SIGTERM before publication discards staged files and returns 130 or 143 respectively. The final publication sequence finishes once started. A forced kill or power loss can leave temporary files. Moving or replacing a destination directory during analysis is checked before publication. Cleanup uses an open handle to the original directory.

Publishing is atomic per file. A later failure can leave earlier exports published. There is a small race between the final check of an existing file and its replacement. Avoid editing a forced destination or moving its parent directory while Sweepglass runs.
