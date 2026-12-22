# Release history

## 1.81.0

- Inspect a folder or measure all its recordings in one read-only command. Stream a single JSON document with each result or failure in filename order.
- Verify the nested results against separate single-recording plans and summaries, including a floating-point file whose samples fail validation after inspection.

## 1.80.0

- Save one JSON report for a whole batch. Preserve the status of each input, including skipped files and comparison failures.
- Protect the report from collisions and from changes after the initial file check. Escape control bytes even in late write errors.

## 1.79.0

- Discover WAV, WAVE and RF64 files in one folder. Expand output names, validate the full set of destinations before analysis and run each file independently.
- Support mixed sample rates and an optional stop on the first failed recording or exceeded comparison tolerance.

## 1.76.0 through 1.78.0

- Use any even Hann length from 16 samples to the FFT size. Correct power scaling and the peak estimator for noninteger padding ratios.
- Specify window and hop durations in milliseconds. Select the smallest suitable radix-2 FFT with `--fft auto`.
- Stage single-recording JSON summaries alongside other exports.

## 1.72.0 through 1.75.0

- Show octave-folded pitch classes in CSV, PNG and SVG. Compare labels with the bundled C, G, Am and F progression.
- Score major and minor triads, suppress ambiguous frames and group detections into intervals and editor labels.

## 1.67.0 through 1.71.0

- Export Mel-band power, MFCCs and their first and second temporal differences. Save axes, coefficients and feature settings in one archive.
- Draw a Mel spectrogram with a raw PNG or a labeled SVG. Check numerical results with an independent NumPy implementation.

## 1.60.0 through 1.66.0

- Measure loudness over time for the selected signal, a channel pair or a speaker program. Export histories, range and an SVG trace.
- Estimate intersample peaks on a 4× grid and plan constant gain against a loudness target and peak ceiling.
- Render a normalized floating-point WAV and measure it again to check the result.

## 1.52.0 through 1.59.0

- Compare a selection against a second WAV. Save sample errors, spectra, timelines, paired channels, a difference signal and a pass or fail report.
- Review differences with labels, embedded cues and marked plots. Find CLI options offline and run the reorganized guides as release tests.

## 1.46.0 through 1.51.0

- Reassign energy in time and frequency. Export reassigned coordinates and sharpen images of transients or sweeps.
- Read floating-point WAVs with explicit opt-in and write binary64 audio. Save linear amplitudes or complex spectra as NPY matrices and bundle their axes and metadata in NPZ.

## 1.45.0

- Print selected signal levels, spectral descriptors and aggregate peaks as JSON. Use `--summary` alone or alongside regular exports.
- Include the entire real selection in the signal meter and keep the ordinary STFT frame grid for spectral statistics.
- Verify independent direct transforms, extreme PCM precision and a failed output write. Confirm unchanged output across 31 simultaneous exports.

## 1.44.0

- Export the removed part of a filter or noise-reduction pass. Write both tracks together or the residual alone.
- Subtract the final PCM32 codes in a wider accumulator, count difference overflows separately and verify exact reconstruction wherever the residual fits.
- Exercise 9,352 samples across 17 end-to-end configurations, including deliberate clipping and partial final windows.

## 1.43.0

- Add a median of up to 31 block means per noise bin. Use all complete frames with bounded memory and report the plan before processing.
- Compare the two estimators on a short reference containing an unwanted burst of the signal. Include the input, both profiles, both outputs and their dominant peaks.
- Test unequal block lengths, even and odd medians, extreme powers, padded transforms and outlier rejection.

## 1.42.0

- Learn a noise profile from a separate WAV at the same sample rate. Select its channel and sample range independently of the main recording.
- Validate both files before writing. Keep both input paths out of inspection JSON and protect each source from replacement.
- Verify that the extracted reference reproduces the same 257 power rows and 16,384 output samples.

## 1.41.0

- Learn a stationary noise profile from a sample range. Export its mean bin powers and apply bounded spectral subtraction to the requested band audio.
- Check the reconstructed samples with an independent direct DFT and inverse synthesis. Verify that 28 simultaneous outputs keep measuring the original passage.
- Measure recovery of a clean chirp with matched, unrelated and contaminated reference passages in `make noise-sweep`.

## 1.40.0

- Plot WAV cue IDs below both the waveform and the spectrogram. Group nearby markers, keep both endpoints and count positions beyond the frame grid.
- Compare saved markers with fresh attack and activity detections in one view.
- Test rational marker positions across odd hops, dense tables, cropped audio and pooled images.

## 1.39.0

- Store detected attacks, activity starts or note starts as numeric WAV cues. Reuse their IDs for follow-up measurements and editing.
- Bound the staged output before processing and fill in the actual size after the last detection. Preserve simultaneous reports on the input timeline.
- Verify exact PCM, marker offsets, end-of-stream detections, alignment trims and safe failure when the marker table is full.

## 1.38.0

- Carry numeric WAV markers into mono, filtered and time-aligned clips with `--copy-cues`. Rebase both position fields while preserving IDs at either endpoint.
- Include marker bytes in inspection, RIFF and RF64 size calculations. Omit empty tables.
- Reopen the clips with Sweepglass and optionally FFprobe. Verify their samples against plain exports and their markers against the original recording.

## 1.37.0

- Read numeric cue points in RIFF and RF64 files. Export the absolute sample positions, selection offsets, times and original position values.
- Select any analysis or clip by cue ID. Keep markers on both selection boundaries and compare the selected audio to the original samples.
- Verify malformed and maximum-size tables, simultaneous markers and a marker at the end of the recording.

## 1.36.0

- Save a monophonic melody as a standard type 0 MIDI file. Choose a beat grid and preserve rests, adjacent releases and the complete selection duration.
- Stream MIDI events into a staged file and fill the track length after writing. Verify the result with an independent parser and optionally a local Java MIDI reader.
- Accept representable subnormal decimal settings. Continue rejecting overflow, nonfinite inputs and values that underflow to zero.

## 1.35.0

- Group pitch observations into timed notes, export the intervals as CSV or editor labels and choose an A4 tuning reference.
- Bridge short unvoiced gaps between matching pitches. Report the geometric mean frequency and average cents and clarity across voiced observations.
- Compare a 19-frame melody with four expected notes, including a one-frame rest and a short rejected pitch.

## 1.34.0

- Set a separate floor and ceiling for the spectrogram and the octave band chart. Preserve every analysis value and show the range in the PNG, SVG and inspection plan.
- Keep close labels readable using offsets from the stated ceiling when necessary. Verify the complete 256-color palette and pooled linear and logarithmic rasters.
- Reveal five harmonics in each of three quiet calls and show that both runs export the same 434 peak rows.

## 1.33.0

- Fit DC and 2 to 16 orders of a known test tone jointly in each unwindowed frame. Report absolute and relative harmonic levels, THD and residual RMS at the exact requested frequency.
- Add an inspection row count and mark incomplete fits and unusable denominators with blank fields.
- Verify 1% and 0.1% THD on a 24-bit reference recording. Show the effects of unrelated interference and an incorrect fundamental. Compare the native fit with independent QR solutions.

## 1.32.0

- Write editor point labels at absolute window centers. Add spectral onset markers to the waveform and spectrogram independently of activity intervals.
- Bound each strip to 192 groups and retain exact positions of the strongest changes. Preserve all observations in the CSV and label file.
- Show one continuous event and four attacks on the same two charts. Check timing against sample indices, including cropped views and dense streams.

## 1.31.0

- Report positive, negative and total spectral change between adjacent windows with `--flux`. Compare square roots of Hann bin powers across a selected band.
- Export local maxima with `--onsets`, an inclusive rise threshold and a bounded look-ahead radius. Show exact flux rows and a maximum onset count during inspection.
- Measure four note attacks within one hop during one sustained event. Compare against direct DFTs and exercise earliest-tie handling across 98,410 short streams.

## 1.30.0

- Export a standalone SVG of average and strongest frame power with `--band-plot`, including exact bin ranges and maximum times for every occupied band.
- Preserve gaps on a logarithmic frequency axis and give DC its own slot. Distinguish silence from a display floor that hides the signal.
- Compare chart geometry with the DFT-tested band table and inspect the 24-band example alongside its numeric table.

## 1.29.0

- Filter peak and tracking candidates by spectral prominence and minimum frequency spacing before applying the per-frame limit. Preserve the measured amplitude and frequency of each survivor.
- Use `--prominence-db 0` for diagnostics without discarding peaks. Measure the full spectrum even if the output shows only a narrow crop.
- Compare three peak lists from the same sine, reducing 117 candidate rows to 13. Test the linear-time filter passes against direct searches and check track overlays separately from event markers.

## 1.28.0

- Pack the two real channels into one complex FFT for delay measurement. Recheck cases near the tie boundary using separate transforms to preserve timing decisions.
- Add `make delay-sweep` with 2,592 synthetic estimates, 864 independent integer comparisons and a machine-readable CSV mode.
- Compare CLI versions on a fixed 30-second fixture. The new implementation used 32% less median CPU time for 2,048-sample windows and 38% less for 65,536-sample windows on the test machine.

## 1.27.0

- Group all 59 options into eight task-oriented help pages. Look up a topic or a flag, including `--help --phase` and `-h bands`, to get a short explanation and a runnable example.
- Suggest unambiguous nearby spellings for unknown flags, including swapped characters. Preserve the original error and never run a suggested option automatically.
- Correct singular counts in completion messages. Execute the eight built-in examples on every clean release and verify their SVG, CSV, WAV or inspection output.

## 1.26.0

- Group Hann power into whole or fractional octaves with `--bands` and `--bands-per-octave`. Report RMS, mean power and the frame with the strongest simultaneous band power.
- Account for selected DC separately. Include every selected bin once, and show the exact row count in `--inspect`.
- Compare 26 example rows to 513 Welch bins, including a 2,250 Hz tone whose Hann lobe straddles two bands.

## 1.25.0

- Select two distinct channels by number, speaker or a combination for stereo reports and copies, mid and side. Use `--pair` to reorder stereo or compare sources inside a multichannel recording.
- Show resolved channel numbers in inspection plans. Keep the all-channel mix, meters and individual channel selections independent.
- Verify all 4,096 stereo pairs in a surround extraction and compare every pair consumer against independently generated two-channel references. Extend the optional offline FFmpeg check to 16 stereo WAV exports.

## 1.24.0

- Write a timing-corrected stereo PCM32 WAV from a signed sample lag, with optional right-channel polarity inversion. The aligned copy contains only overlapping samples and leaves all simultaneous analyses on the original timeline.
- Include the precise source indices, result length, container and byte counts in `--inspect`. Reuse the PCM32 encoder for both mono and stereo RIFF or RF64 files.
- Reanalyze a saved clip to verify zero residual lag and a positive match. Check block boundaries, all PCM widths, saturation at the negative rail and sample-exact timing.

## 1.23.0

- Estimate stereo timing from the signed cross-correlation of each pair of frames with `--delay` and `--max-lag`. Report the next-best absolute match so periodic or repeated sounds can be recognized as ambiguous.
- Include the expected delay row count in inspection plans and a six-frame pulse example with opposite directions, inverted polarity, tied echoes and a missing channel.
- Check direct time-domain sums, PCM32 offsets, padded windows, ties and side-by-side exports.

## 1.22.0

- Append frame-start phase and instantaneous frequency to peaks, the complete spectrum or both. Derive both fields from the existing transform without changing the measured values.
- Use the same bin in adjacent frames regardless of rank or threshold. Leave unsupported fields blank after silence and at ambiguous phase advances.
- Add a checked 997.3 Hz example and independent phase, wraparound and moving-tone tests.

## 1.21.0

- Choose the Hann duration independently of the FFT length. Zero-pad a short window for a denser frequency grid while retaining its frame centers and timing.
- Correct the power scaling for the denser grid, preserve the pitch cadence, extend band reconstruction and fit peaks using neighbors one natural Hann interval away.
- Verify every one of the 91 window and transform length pairs, check against independent forward and inverse DFTs, and compare tracking under a fixed frequency grid.

## 1.20.0

- Compare the two stored channels by frequency with one-sided Welch power densities, complex cross-spectra, magnitude-squared coherence and right-minus-left phase.
- Leave unsupported coherence and phase fields blank while retaining the underlying measurements. Add a four-tone stereo example with three fixed relationships and one changing relationship.
- Retain phase in the packed real FFT and verify complex values against the direct long-double DFT.

## 1.19.0

- Reconstruct selected frequency bins as audio using periodic Hann analysis and synthesis with overlap normalization at every hop phase. Include the original endpoints and incomplete tail.
- Allow separate attenuation, report clipped samples and plan the number of synthesis transforms. A full-band selection bypasses the transform for exact PCM32 identity at unity gain.
- Share the complex FFT pair with pitch detection. Verify complementary audio bands, phase, direct inverse-transform accuracy and existing pitch outputs.

## 1.18.0

- Save the selected signal as a mono PCM32 WAV at the original sample rate, including tails and excluding frame padding. Audition one speaker or an exact detected interval.
- Report the expected container and byte counts in the JSON plan. Use RF64 when the RIFF size field runs out of space.
- Add independent integer quantization tests, sample-for-sample clip verification and an optional local FFmpeg round trip.

## 1.17.0

- Export event labels as three tab-separated fields on the original recording timeline. Timestamps preserve single-sample distinctions even at the maximum sample rate.
- Show numbered event strips beneath waveform and spectrogram charts. Each strip follows its chart's time grid and groups intervals only when display gaps are narrower than one drawing unit.
- Cross-check the label text and both SVG timelines against the measured intervals. Keep exact events available in CSV and text regardless of display grouping.

## 1.16.0

- Export a standalone waveform SVG and a matching CSV of signed extrema, their first sample positions, means and RMS. Both use the full selected signal, including the final tail.
- Bound storage by the requested number of columns. Plan dimensions with `--inspect` and change aggregation with `--columns`.
- Check exact sample partitioning for large RF64 inputs, SVG coordinate agreement, accessible labels and interactions with frame-based exports.

## 1.15.0

- Measure per-channel DC, RMS, AC RMS, sample peaks and their locations, crest factors, digital zeros and runs at PCM limits. Include the complete selection without counting overlapped samples more than once.
- Add a four-channel sound check and independent numeric checks across every valid PCM precision. Test that malformed padding in a measured tail leaves existing outputs intact.
- Time Welch density and per-channel measurements in the offline benchmark.

## 1.14.0

- Decode left-aligned integer PCM with fewer valid bits than the container. Check low padding bits in every channel of each decoded sample frame.
- Inspect the speaker layout and select named speakers on recordings with a declared mask. Added a six-channel example using 20 bits in 24-bit words.
- Resolve a compiler shadow warning in version reporting.

## 1.13.0

- Add a one-sided Welch density table with one row per selected bin, mean power, maximum measured amplitude and time of its first occurrence.
- Add a linked export guide and check local Markdown headings and links during packaging. Help and version flags work after an input filename. Channel diagnostics include mix, mid and side.
- Test Welch normalization against a direct DFT, time-domain integration and quiet contributions after loud frames.

## 1.12.0

- Export intervals where selected-band power meets a dBFS threshold. Filter short detections or bridge brief gaps without including quiet observations in active statistics.
- Constant frames use the exact periodic Hann response. A full-scale constant reaches a 0 dBFS power threshold at every window size.
- Report exact sample boundaries, mean power and the strongest bin on the most energetic frame. The demo isolates three calls in a high-frequency band.

## 1.11.0

- Open RF64 integer PCM, including files larger than 4 GiB. Inspect the container and seek directly to exact sample indices.
- Preserve exact large counts in the JSON plan and protect image sizing, display coordinates and axis ticks from overflow.
- Added an RF64 demo, a sparse multi-gigabyte regression, malformed-header checks and optional local FFmpeg interoperability tests.

## 1.10.0

- Add a labeled SVG overlay of up to six measured tone tracks. Plot IDs match the full track CSV, and lines break at missing observations.
- Bound path storage per track using chronological extrema in each display column. Test dense traces, changing ranks, log axes and crossings against independent CSV geometry.
- Include a crossing-chirp plot with a checked legend and exact path breaks in the demo.

## 1.9.1

- Keep a handle to the destination directory throughout staging and cleanup. Moving the directory now aborts publication when detected, and a replacement at a staging filename is left intact.
- Interrupt or terminate a running analysis with SIGINT or SIGTERM. In-progress files are discarded before publication. File size limits report the failed target.

## 1.9.0

- Analyze stereo mid and side signals, compare four RMS levels, and quantify mono cancellation through correlation and side power fraction. All exports can share a single read of the WAV.
- Added five synthetic stereo frames, a CSV reference and independent integer-moment checks across all PCM depths.
- Check every output again before publication. A new file appearing during analysis is protected even under `--force`. A write failure now identifies the destination and operating system error.

## 1.8.0

- Reusing an exported dBFS value as an inclusive peak floor consistently preserves the equal-level peak. PNG metadata records the exact floor and 0 dBFS stays bright even in an extremely narrow display range.
- A monophonic pitch CSV reports the fundamental, periodicity score, nearest note and cents offset. It keeps a row for every frame.
- Added a synthetic comparison between the strongest spectral peak and pitch, plus silence and a deliberately detuned note.

## 1.7.0

- Inspect WAV structure and preview frame counts, CSV sizes and image limits in JSON before decoding audio.
- A locale-independent CSV writer uses short, round-trippable numbers and writes a complete line at a time.

## 1.6.0

- Track peaks through level changes, crossings and short gaps. Each emitted point links to a measured peak and identifies whether its frequency comes from the original bin or a sub-bin estimate.
- The demo checks a pair of crossing chirps against their analytic frequencies over 272 frames.

## 1.5.0

- A frame-by-frame CSV reports sample RMS and peak alongside selected-band power, centroid, bandwidth, 85% rolloff and spectral flatness.
- Native and independent CLI tests verify the power normalization, silence and padding conventions, and the interaction with frequency selection.

## 1.4.1

- Resolve exact logarithmic half-bin midpoints upward, including cases where floating-point evaluation falls a few units below the tie.

## 1.4.0

- Logarithmic PNG and SVG views make lower harmonics easier to distinguish while retaining the original CSV measurements.
- Each positive bin contributes even when several high frequencies share a pixel. An independent geometric oracle checks both full and reduced image sizes.

## 1.3.1

- Very small negative dBFS legend values use scientific notation to avoid duplicate zero labels.

## 1.3.0

- Self-contained SVG plots include measured axes and a labeled dBFS color scale.
- Combined SVG and PNG exports share a single compression pass. Tests verify that both contain the same raster.

## 1.2.0

- Optional three-bin Hann estimates for isolated tones between bins. Measured levels, bin numbers, ranking and threshold decisions are unchanged.
- Added an off-bin WAV example and validation against analytical tones across the entire FFT range.

## 1.1.0

- Analyze an exact time interval by seeking directly to the selected audio. CSV times remain relative to the original file.
- Restrict the spectrogram and CSV outputs to an inclusive range of FFT bin centers. A cropped boundary does not introduce false local maxima.
- Added a crossing-chirp selection to the demo and tests for failed writes and competing exporters.

## 1.0.0

- Native C++17 CLI for integer PCM WAV, periodic Hann STFT, ranked peaks, all-bin spectra and PNG spectrograms.
- Includes a synthetic example, direct DFT comparisons, black-box tests, a timing harness and a clean-extraction release check.
