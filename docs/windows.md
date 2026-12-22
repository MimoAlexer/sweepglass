# Choosing the time and frequency grids

Three independent settings control a spectrogram. The sample rate R comes from the WAV file.

| Setting | What it determines | Example at 16 kHz |
| --- | --- | --- |
| `--window 256` | Real sample count M under the periodic Hann | 16 ms of audio |
| `--hop 64` | Distance H between window starts | 4 ms between columns |
| `--fft 2048` | Number N of transform points | 7.8125 Hz between bin centers |

Choose any **even** M from 16 through N. The FFT length N must be a power of two through 65,536. An even length places the periodic Hann center on an exact sample. By default M equals N. The default hop is M/4 rounded down. Set H between 1 and M, or at most M/2 when reconstructing frequency bands.

For the common speech-analysis grid of 25 ms windows with a 10 ms hop at 16 kHz, [use M = 400, H = 160 and N = 512](input-guide.md#use-a-25-ms-window). The padding factor 512/400 is 1.28. The FFT samples a 40 Hz natural interval every 31.25 Hz. Power calculations use the full ratio.

## Specify durations

`--window-ms` and `--hop-ms` take a positive decimal duration in milliseconds with up to six fractional digits. Exact integer arithmetic converts the requested duration to a sample count. The nearest **even** count is used for the window and the nearest **whole** count for the hop. At a tie, both round upward. The converted counts must still satisfy the limits above.

| Sample rate | 25 ms window | 10 ms hop | `--fft auto` |
| ---: | ---: | ---: | ---: |
| 8,000 Hz | 200 | 80 | 256 |
| 16,000 Hz | 400 | 160 | 512 |
| 44,100 Hz | 1,102 | 441 | 2,048 |
| 48,000 Hz | 1,200 | 480 | 2,048 |

For example, at 44,100 Hz a request for 25 ms covers 1,102.5 samples. The closest even length is 1,102. Each frame advances by the same rounded hop in samples. With a fractional requested hop, the frame centers can gradually diverge from an ideal sequence of unrounded times. Read the exported sample indices for the actual positions.

Choose either samples or milliseconds for each setting. Mixing `--window-ms 25` with `--hop 160` is fine. Giving both `--hop` and `--hop-ms` is an error. `--fft auto` chooses the smallest power of two containing the explicit window. Omitting `--fft` keeps the ordinary 2,048-point default.

## Make a choice

- For rapid changes, shorten the window. A tone that moves 2,640 Hz per second sweeps through about 42 Hz during 16 ms and 338 Hz during 128 ms.
- For two close, steady tones, increase the observation time. The natural interval of an M-sample window is R/M. A periodic Hann tone has first nulls about two such intervals on either side of its center.
- For a denser view of a fixed window, increase N while keeping M constant. Sweepglass appends N−M zeros after tapering. This samples the same continuous-frequency response at more points. It cannot restore details already blended within the window.
- For a finer time grid, decrease H. More frames take longer and overlap more. The apparent smoothness of the display increases even when the underlying observations are strongly related.

In [the example](../examples/padded.svg), the FFT is eight times the window length. Every eighth bin corresponds to the center frequency of a bin from a 256-point transform. The other bins describe how the spectrum varies between those centers. A threshold in bins, such as the tracker speed limit, refers to the finer grid.

## Timing

Frame j starts at S + jH for selection start S. Its center is S + jH + M/2, measured in original sample indices. The number of complete frames is `1 + floor((L−M)/H)` for L ≥ M. A shorter selection gets one frame with M−L missing samples filled in as zeros before tapering.

Inspection distinguishes these missing input samples (`stft.padded_samples`) from the zeros added to every transform (`stft.zero_padding_per_frame`). The latter always equal N−M. Neither kind of padding is written into a waveform, channel report or audio export. Pitch and stereo levels operate on the M-sample time grid.

## Scale and cost

Amplitude calibration uses the sum of the active Hann weights, M/2. The squared Hann weights sum to 3M/8. For one-sided amplitude A, an interior bin contributes `A² M/(3N)` to mean-square power. DC and Nyquist contribute twice that value. The bin width is R/N. Dividing by the width gives the one-sided power density. Summing the full band still gives the Hann-weighted mean square, independent of padding.

A larger N increases transform work and the number of rows in a dense spectrum CSV. A smaller M can also increase the number of frames if you keep the default hop. Check `--inspect` before processing a long recording. The [reconstruction notes](reconstruction.md) describe window coverage at the ends of the selection, and the [estimator notes](estimator.md) cover optional peak refinement.
