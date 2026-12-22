# Choose an export

[Quick start](../README.md) · [Options](options.md) · [Verification](verification.md)

The row counts below use the complete demo recording with FFT 1024 and hop 80. Combine outputs in a single run to share decoding and analysis. Use [the JSON plan](input-guide.md#check-size-before-exporting) to check counts for another input.

| What do you want to see? | Option | Output for this example |
| --- | --- | --- |
| [Batch results](batch-guide.md#read-one-batch-report) | `--batch-report` | JSON with status for each file, totals and aggregate exit code |
| [Whole-recording measurements](summary.md) | `--summary`, `--summary-file` | JSON levels, spectral shape and aggregate peaks |
| [Clip between WAV markers](input-guide.md#select-a-passage-by-wav-cue) | `--cues`, `--start-cue`, `--end-cue` | Numeric IDs and exact sample offsets |
| [Store detections in an audio clip](input-guide.md#turn-detections-into-wav-markers) | `--embed-cues` | Reusable onset, event or note markers |
| [Compare source markers with detections](input-guide.md#compare-stored-cues-with-measured-attacks) | `--mark-cues` | Cue IDs on the waveform or spectrogram |
| [When and where sound occurs](display-guide.md#read-a-labeled-plot) | `--plot`, `--png` | Labeled SVG or raw 1,268 × 513 PNG |
| [Sharpen sweeps and short events](display-guide.md#bring-brief-sounds-and-sweeps-into-focus) | `--reassign-image` | Plot the strongest relocated measurement per pixel |
| [Locate a sound within a window](peaks-guide.md#locate-a-click-or-a-tone-inside-one-window) | `--reassign` | Three extra columns for peak or spectrum measurements |
| [Quiet details](display-guide.md#brighten-a-quiet-recording) | `--display-floor-db`, `--ceiling-db` | Set the color scale independently of the peak threshold |
| [Peaks and levels over time](display-guide.md#see-the-waveform) | `--waveform`, `--envelope` | Signed waveform SVG and 1,152 matching CSV rows |
| [Reduce a steady background](audio-guide.md#reduce-a-steady-background) | `--noise-range`, `--band-audio` | Noise power per bin and processed PCM32 audio |
| [Hear the removed audio](audio-guide.md#listen-to-what-the-filter-removed) | `--residual-audio` | Sample-aligned difference after filtering and gain |
| [How a frequency band sounds](audio-guide.md#listen-to-a-frequency-band) | `--band-audio` | The selected FFT bins reconstructed as mono PCM32 WAV |
| [Normalize a recording](audio-guide.md#normalize-a-recording) | `--normalized-audio`, `--target-lufs` | Gain-adjusted mono, stereo or multichannel WAV, with a second measurement |
| [Keep the original signal precision](channels-guide.md#save-a-full-precision-mono-copy) | `--float-audio` | Selected mono signal as a binary64 float WAV |
| [A section you can listen to](audio-guide.md#listen-to-an-interval) | `--audio` | Mono PCM32 WAV of the selected signal |
| [Fast sweeps on a fine grid](display-guide.md#choose-a-window-and-frequency-grid) | `--window`, `--fft` | Choose the observation time independently of the bin spacing |
| [The strongest frequencies](peaks-guide.md#estimate-a-tone-between-bins) | `--peaks` | Up to five peaks per frame by default |
| [Frequency from phase change](peaks-guide.md#measure-frequency-from-phase-change) | `--phase` | Two extra columns on peaks or the complete spectrum |
| [How to reduce nearby peaks](peaks-guide.md#filter-nearby-peaks) | `--prominence-db`, `--peak-spacing-hz` | Keep local maxima that stand out and are sufficiently far apart |
| [How a tone moves](music-guide.md#follow-two-moving-tones) | `--tracks`, `--overlay-tracks` | One row per observed peak, optional SVG paths |
| [Distortion of a known test tone](music-guide.md#measure-harmonic-distortion) | `--harmonics`, `--fundamental-hz` | Harmonic amplitudes, total harmonic distortion and residual RMS |
| [Playable MIDI notes](music-guide.md#export-a-melody-as-midi) | `--midi` | A type 0 MIDI file with the selected melody and rests |
| [A melody as note intervals](music-guide.md#group-a-melody-into-notes) | `--notes`, `--note-labels` | Group pitch observations and import timed notes into an audio editor |
| [Chromagram](display-guide.md#see-notes-across-octaves) | `--chroma-png`, `--chroma-plot` | Class RMS in dBFS on twelve labeled rows |
| [Timed chord labels](music-guide.md#export-chord-intervals) | `--chords`, `--chord-labels` | Four chord spans and editor labels |
| [Major and minor triads](music-guide.md#check-major-and-minor-triads) | `--triads`, `--triad-db` | Frame-by-frame scores and accepted chords |
| [Notes sounding together](music-guide.md#measure-pitch-classes) | `--chroma`, `--a4-hz` | Twelve pitch-class powers across four triads and rests |
| [The note played by a single source](music-guide.md#estimate-the-pitch-of-a-single-note) | `--pitch` | 1,268 pitch rows |
| [Floating-point audio](channels-guide.md#read-a-floating-point-wav) | `--allow-float` | Accept normalized 32-bit and 64-bit IEEE samples |
| [A recorded speaker](channels-guide.md#select-a-speaker-by-name) | `--channel SR` | Analyze one speaker in a declared layout |
| [Any two channels in a recording](channels-guide.md#choose-a-channel-pair) | `--pair SL,SR` | Ordered inputs for stereo reports, mid, side and a stereo WAV copy |
| [Intersample peaks](channels-guide.md#find-peaks-between-samples) | `--true-peaks` | Four-times grid peaks, quarter-sample position and full-scale flag |
| [Levels, silence and full-scale runs](channels-guide.md#check-individual-channel-levels) | `--channel-stats` | One row per stored channel across the complete selection |
| [See differences on a chart](comparison-guide.md#see-differences-on-the-timeline) | `--mark-errors` | Numbered intervals under either SVG timeline |
| [Jump to sample differences](comparison-guide.md#locate-differences-in-an-audio-editor) | `--error-ranges`, `--error-labels` | Exact intervals and matching editor labels |
| [Check a copy against a tolerance](comparison-guide.md#test-a-copy-against-a-reference) | `--compare-summary`, `--check-error` | Whole-selection JSON and a pass or fail status |
| [Hear what changed](comparison-guide.md#listen-to-the-difference-between-recordings) | `--pair-audio`, `--difference-audio` | Synchronized stereo and half-scale mono difference |
| [Find a delay between recordings](comparison-guide.md#check-timing-and-errors-over-time) | `--compare-frames` | Level, error and lag by frame, with two timelines |
| [Compare two versions of a recording](comparison-guide.md#compare-two-recordings) | `--reference`, `--compare` | Gain, phase, coherence and difference power per bin |
| [Which frequencies agree across stereo](channels-guide.md#compare-stereo-channels-by-frequency) | `--coherence` | One row per bin, with left and right power, coherence and phase |
| [A timing-corrected stereo copy](channels-guide.md#apply-a-measured-delay) | `--aligned-audio` | Stereo PCM32 WAV of the overlapping samples |
| [Which channel arrives later](channels-guide.md#measure-stereo-delay) | `--delay` | One lag, its signed correlation and a competing score per stereo frame |
| [Whether channels cancel](channels-guide.md#check-what-disappears-in-mono) | `--stereo` | One row per frame on a two-channel recording |
| [Changes inside a sustained sound](events-guide.md#find-changes-in-a-steady-sound) | `--flux`, `--onsets` | Rising and falling spectral changes and their strongest attacks |
| [Point labels and onset markers](events-guide.md#mark-attacks-for-editing) | `--onset-labels`, `--mark-onsets` | Editor time points and numbered chart markers |
| [Intervals of activity](events-guide.md#find-bursts-in-a-frequency-band) | `--events`, `--labels`, `--mark-events` | Up to 634 intervals as CSV rows, text labels or SVG markers |
| [Loudness timeline](levels-guide.md#compare-quiet-and-loud-passages) | `--loudness-plot` | SVG of 400 ms, three-second, integrated and gate levels |
| [Gain planning](levels-guide.md#plan-a-level-change) | `--target-lufs`, `--ceiling-dbtp` | Constant gain for an integrated target and peak ceiling |
| [Loudness range](levels-guide.md#compare-quiet-and-loud-passages) | `--loudness-range`, `--loudness` | Gated 10th and 95th percentiles and their difference |
| [Multichannel loudness](levels-guide.md#measure-a-multichannel-recording) | `--loudness-mode`, `--pair` | Front pair, folded mono and 5.1 measurements |
| [Loudness of a selected signal](levels-guide.md#measure-loudness-over-time) | `--loudness`, `--loudness-history` | Integrated LUFS, two maxima and 64 timed readings |
| [Levels and spectral shape over time](levels-guide.md#measure-energy-and-frequency-content) | `--features` | 1,268 frame summaries |
| [Cepstral coefficients](levels-guide.md#summarize-the-spectral-shape) | `--mfcc`, `--mfcc-count`, `--mfcc-floor-db` | One row per frame, c0 first |
| [Changes in the coefficients](levels-guide.md#follow-changes-in-the-coefficients) | `--mfcc-deltas`, `--delta-radius` | Six slopes and six accelerations per frame |
| [Feature archive](levels-guide.md#save-a-feature-matrix) | `--features-npz` | Mel powers, MFCCs, slopes and accelerations with time and frequency axes |
| [Mel spectrogram](display-guide.md#draw-a-mel-spectrogram) | `--mel-png`, `--mel-plot` | Filter RMS by time, labeled in Hz and dBFS |
| [Mel filter powers](levels-guide.md#compare-mel-filter-powers) | `--mel`, `--mel-bands` | Frame-by-frame triangular band powers, RMS and levels |
| [Power in octave bands](levels-guide.md#compare-octave-bands) | `--bands` | Mean, RMS and strongest frame in each occupied band |
| [Octave band chart](levels-guide.md#read-an-octave-band-chart) | `--band-plot` | Compare average power with short bursts in a labeled SVG |
| [Average power by frequency](levels-guide.md#compare-average-power-by-frequency) | `--psd` | 513 bin summaries |
| [A portable spectral dataset](input-guide.md#keep-the-spectrum-and-axes-together) | `--npz` | Compressed coefficients, coordinates and metadata |
| [Spectra for numerical analysis](input-guide.md#save-numerical-arrays) | `--matrix`, `--complex-matrix` | Memory-mappable NPY arrays with frames as rows |
| [Every measured amplitude](../README.md#how-to-read-the-results) | `--spectrum` | 650,484 frame and bin pairs |

See [all options](options.md#options), [limits](../README.md#limits-and-cost) and [verification commands](../README.md#verify-and-measure).
