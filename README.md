# Sweepglass

Sweepglass is a native, offline WAV analyzer. It turns integer PCM and opt-in IEEE float recordings into spectrograms, waveform plots and CSV tables of peaks, tone tracks, pitch, stereo levels, activity intervals, FFT bins and frame measurements. Use `--summary` for a quick JSON report. Analysis outputs share one pass over the selection. Noise reduction learns its reference first. Loudness normalization reads the selection again to write and verify a gain-adjusted WAV.

![A pair of steady tones followed by crossing sweeps and three groups of curved harmonics](examples/calls.svg)

The bundled [6.4-second recording](examples/calls.wav) begins with 750 and 2,250 Hz tones. Two chirps cross, then three synthetic calls trace five harmonics each. Time runs left to right. The bottom row is DC and the top is 8 kHz. Brightness follows peak amplitude in dBFS.

## Restore bundled fixtures

The repository stores the original binary fixtures losslessly inside [binary-fixtures.zip](binary-fixtures.zip). From the repository root, verify the archive and unpack before running the commands below:

```sh
printf '%s  binary-fixtures.zip\n' ede720560a07b8909901a0ebb266cb32b292e619b6ca536606f6f107d1889d57 | sha256sum -c -
python3 -m zipfile -e binary-fixtures.zip .
```

The [source manifest](release-manifest.sha256) records all original file hashes (except README.md, which includes these repository-specific instructions). All original source, documentation, test code and synthetic fixtures are preserved.

## Build and try it

Use a POSIX system with IEEE binary32 and binary64 arithmetic, a C++17 compiler and standard library including floating-point `std::to_chars`, GNU Make and zlib headers and library. The build was tested on Linux with GCC 14.2 and zlib 1.3.1. The executable uses no Python, network services, credentials or external FFT package.

From the extracted project directory, run

```sh
make
./sweepglass examples/calls.wav --fft 1024 --hop 80 --top 5 --floor-db -72 \
  --png calls.png --plot calls.svg --peaks peaks.csv
```

Open `calls.svg` and look at frame 64 in `peaks.csv`. The [raw PNG](examples/calls.png) has 1,268 columns and 513 rows. The frame is centered at 0.352 seconds.

| Rank | Bin | Frequency | Peak amplitude | dBFS |
| ---: | ---: | ---: | ---: | ---: |
| 1 | 48 | 750 Hz | 0.5000046 | −6.021 |
| 2 | 144 | 2,250 Hz | 0.2500014 | −12.041 |

The small deviations from 0.5 and 0.25 come from quantizing the demo to 16-bit PCM. To synthesize the WAV, analyze it and check these values yourself, run `make demo`. It refreshes the demonstration files in `demo-output/`. This and the other developer commands require Python 3.9 or newer and only its standard library.

### Measure a recording and save its report

```sh
./sweepglass examples/calls.wav --fft 1024 --hop 256 --end-s 1 --top 2 --summary
```

The [JSON result](examples/summary.json) gives signal RMS 0.373699 over all 16,000 samples and a spectral centroid near 1,050 Hz over 59 complete windows. The final 128 samples contribute to the signal levels. The two strongest persistent peaks are 750 and 2,250 Hz.

To keep the same report on disk, run

```sh
./sweepglass examples/calls.wav --fft 1024 --hop 256 --end-s 1 --top 2 \
  --summary-file summary.json --quiet
```

Add `--summary` to an export to send just the measurement JSON to standard output after the files are written. The [field guide](docs/summary.md) explains peak ranking, silence and coordinate conventions. Use `--inspect` to plan a job before decoding the recording.

## Find a command offline

Run `./sweepglass --help` to see every flag grouped by task. Add a topic for a shorter page with an example that works from the extracted directory. You can also look up an option directly.

```sh
./sweepglass --find "noise profile"
./sweepglass --help stereo
./sweepglass --help bands
./sweepglass --help --phase
```

Use `./sweepglass --find "noise profile"` to search by name and description. Search ignores case and treats punctuation as word separators. Each word must match part of the same option entry. A query can be up to 256 bytes. No matching option is a valid empty result.

The nine topics are `input`, `display`, `tones`, `levels`, `compare`, `stereo`, `events`, `audio` and `files`. The commands for `bands` and `--phase` open the levels and tones topics. If an unknown flag closely resembles one recognized option, the error suggests the spelling. A suggestion never runs a command.

## Choose an export

| Task | Start with |
| --- | --- |
| [Plan a selection, use WAV markers or save arrays](docs/input-guide.md) | `--inspect`, `--cues`, `--npz` |
| [Analyze a folder of recordings](docs/batch-guide.md) | `--batch`, `--summary-file`, `--batch-report` |
| [Draw a waveform or sharpen a spectrogram](docs/display-guide.md) | `--waveform`, `--plot`, `--reassign-image` |
| [Measure tone frequency and phase](docs/peaks-guide.md) | `--peaks`, `--refine`, `--phase` |
| [Choose speakers or correct a stereo delay](docs/channels-guide.md) | `--channel`, `--pair`, `--delay` |
| [Follow tones or transcribe a melody](docs/music-guide.md) | `--tracks`, `--chroma`, `--pitch`, `--notes`, `--midi` |
| [Locate activity and attacks](docs/events-guide.md) | `--events`, `--onsets`, `--labels` |
| [Extract audio and reduce steady noise](docs/audio-guide.md) | `--audio`, `--band-audio`, `--noise-file` |
| [Compare two recordings or test a copy](docs/comparison-guide.md) | `--reference`, `--compare-summary`, `--check-error` |
| [Measure loudness over time](docs/levels-guide.md#measure-loudness-over-time) | `--loudness`, `--loudness-history`, `--loudness-mode` |
| [Normalize a WAV with peak headroom](docs/audio-guide.md#normalize-a-recording) | `--target-lufs`, `--normalized-audio`, `--ceiling-dbtp` |
| [Measure power across frequencies](docs/levels-guide.md) | `--features`, `--features-npz`, `--mel`, `--psd`, `--bands` |

Browse the [complete export index](docs/exports.md) for examples and output sizes, or see [all options and exit codes](docs/options.md).

## Using your own audio

```sh
# Select channel 2, keep three peaks per frame and bound the image size.
./sweepglass interview.wav --channel 2 --top 3 --floor-db -65 \
  --max-width 1600 --max-height 800 --png voice.png --peaks voice.csv

# Inspect every bin for a short recording, with nonoverlapping windows.
./sweepglass note.wav --fft 512 --hop 512 --spectrum bins.csv
```

## How to read the results

- **CSV.** The peak and full-spectrum tables begin with `frame,start_sample,time_s,bin,frequency_hz,amplitude,dbfs`. Peaks add `rank`, starting at 1 for the strongest. Frame and bin indices start at zero. A silent frame contributes no peak rows. Zero amplitude in the full spectrum is written as `-inf` dBFS.
- **Time.** For rate `R`, window length `M`, hop `H` and selection start sample `S`, frame `j` begins at `S + jH` and its Hann center is `(S + jH + M/2)/R` seconds. Sweepglass uses all complete frames. A nonempty selection shorter than `M` gets one right-zero-padded window, still normalized by the full window sum. Its nominal center may fall beyond the clip. Frame-based exports ignore a partial tail after the last complete frame.
- **Amplitude.** Integer samples are divided by `2^(bits−1)` after centering unsigned 8-bit PCM at 128. IEEE floating-point samples are already normalized. The periodic Hann is `w[n] = 0.5 − 0.5 cos(2πn/M)`. After any requested zero-padding, a packed real radix-2 FFT of length `N` yields bins `0…N/2` at `kR/N` Hz. Each magnitude is divided by the window sum `M/2`. Interior bins are doubled. DC and Nyquist have no mirror and keep their original scale. The dBFS column is `20 log10(amplitude)`. These are one-sided peak amplitudes. A bin-centered isolated sine of peak 0.5 reads about −6.02 dBFS.
- **Peak selection.** The command ranks positive local maxima by decreasing measured amplitude, breaking exact ties by lower bin. An equal plateau keeps its lowest bin except at Nyquist, which wins a plateau touching only that endpoint. DC and Nyquist comparisons allow 64 double-precision epsilons of relative roundoff at the adjacent bin. The Hann window can give an endpoint and its neighbor equal amplitudes. Off-bin tones spread across bins and their tallest bin can read below their true amplitude. The measured columns always report the original bin.
- **PNG.** On the linear scale with no size limits, one column is one analysis frame and one row is one bin. Colors range from deep navy at the display floor to warm white at the ceiling (default 0 dBFS). Values outside that range are clipped for display only. When reduced to `W × B`, frame `j` maps to `floor(jW/frames)`, bin `k` to row `B−1−floor((k−first_bin)B/bins)`. Each pixel keeps the strongest level mapped to it. Here `bins` counts the selected bin centers. CSV precision and resolution are unaffected. The PNG Description field records the analysis settings without the input path.

## Limits and cost

The reader accepts seekable little-endian RIFF/WAVE and RF64/WAVE files with one nonempty data chunk, integer PCM at 8, 16, 24 or 32 bits, or WAVE_FORMAT_EXTENSIBLE integer PCM with 1 through the container width valid bits, left aligned. Unknown chunks are skipped with RIFF padding. Use `--allow-float` for normalized IEEE binary32 or binary64 WAV, including the matching extensible subformats. Compressed formats and streaming inputs are unsupported. Malformed sizes, sample alignment and byte rates are rejected.

The decoder works in 64 KiB blocks. Inspection and cue processing can load up to 65,536 numeric markers. The transform reuses its window, roots and buffers. Fitting harmonics adds a reusable table of 8 × window × harmonic count bytes, at most 8 MiB. The optional integrated loudness meter reserves eight bytes per complete 400 ms block, up to 64 MiB. Its history CSV alone uses a fixed-size ring. The optional [loudness range](docs/loudness.md#loudness-range) adds up to 6.4 MiB. CSV-only spectral analysis needs memory proportional to the FFT length plus a decoder buffer and bounded tracking state. Welch averaging stores one accumulator per selected frequency bin. A JSON summary includes all nonnegative bins in the accumulator to check both neighbors of every peak. The octave summary keeps one per occupied band. Spectral flux retains the preceding selected magnitudes. Onset detection adds up to 4,097 recent rises. Waveform and envelope exports store one record per requested column, plus SVG formatting space when needed. Each frame takes `O(N log N)` transform work. Outputting every bin can dominate both time and storage. A PNG uses one level byte per pixel plus an RGB row and compressor workspace. The cap is 134,217,728 pixels and 1,048,576 columns. Set `--max-width` and `--max-height` for long recordings.

## Verify and measure

Run `make test` for the native and command-line checks. Use `make demo` to regenerate the examples. The [validation guide](docs/verification.md) includes measured accuracy, timing, optional interoperability checks and the clean-extraction release test.
