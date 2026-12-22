# Stereo timing and polarity

Use `--delay FILE` on a stereo recording or a [chosen pair](channels.md#ordered-pairs) when a sound appears at different times on the two channels. A short click or a broadband passage is often easier to align than a steady tone. The [example recording](../examples/alignment.wav) and [CSV](../examples/delay.csv) illustrate both signs, a polarity reversal and an ambiguous echo.

## Read a row

The first four columns are `frame,start_sample,time_s,valid_samples`, as in [the stereo table](channels-guide.md#check-what-disappears-in-mono). The frame center uses the requested window length. Only real, unwindowed samples count toward the measurement.

| Column | Meaning |
| --- | --- |
| `max_lag` | Actual search radius in samples, inclusive in both directions. Short frames restrict it to half the valid sample count, rounded down. |
| `lag_samples` | Integer lag of the right channel relative to the left. A positive value means the right channel arrives later. |
| `lag_ms` | `1000 × lag_samples / sample_rate`. |
| `correlation` | Signed normalized score from −1 to +1 at the selected lag. An inverted match has a negative score. |
| `runner_up_abs` | Highest absolute score at any other tested lag, including the adjacent samples. |

A constant channel or fewer than four samples leaves the last four fields blank. Two nonconstant but unrelated signals can still produce a numeric result. Watch for weak scores, competing scores close in magnitude, sudden jumps between frames or repeated hits at the search boundary. A narrow frequency range can make even an adjacent lag score nearly as well. The search has no confidence threshold.

## Choosing a search range

By default the search covers up to 64 samples in either direction, capped at half the window. At 48 kHz this covers about 1.33 ms if the window is at least 128 samples long. Set `--max-lag` to a larger value to find longer offsets and enlarge `--window` if necessary. An expected delay of 5 ms at 48 kHz needs at least 240 samples of search radius. A 2,048-sample window leaves ample overlap.

The report uses the ordered `--pair`, defaulting to the first and second stored channels on stereo input. It ignores frequency bounds, `--channel` and FFT padding. The time selection, window and hop control which pairs of samples are compared. The final partial tail is skipped under the usual analysis rules. If the whole selection is shorter than one window, it contributes a single row.

## Linear cross-correlation

Subtract each channel's own full-frame mean to obtain `L` and `R`. Normalize the channels separately to unit energy. For lag `d`, the score is

```text
          sum of L[i] × R[i+d] for indices in both frames
c(d) = -----------------------------------------------------
                 sqrt(sum(L²) × sum(R²))
```

The denominator uses both complete frames at every lag. Energy outside the overlap therefore reduces the score. At lag zero this is the ordinary Pearson correlation. Padding to twice the window length before the FFT prevents a sound near one end wrapping into the other. Roundoff can leave tiny nonzero scores for disjoint signals.

The search maximizes `|c(d)|`. Values within 10⁻¹² of the largest absolute score are treated as tied. The smallest absolute lag wins, then the negative lag if the distances are equal. A runner-up can therefore exceed the selected magnitude by up to that tolerance. At frame 4 in the example the two equal echoes produce absolute scores of 1/√2. The recorded lag of −16 is the tie rule, with +16 just as plausible.

## Save an aligned copy

Use `--aligned-audio FILE` to produce a stereo PCM32 WAV. The default lag is zero. Set `--lag-samples` to the observed signed lag, between −32,768 and +32,768. Positive lag skips that many initial samples in the right channel. Negative lag skips that many in the left. `--invert-right` multiplies the retained right samples by −1. It is independent of the lag sign.

If the selection starts at sample `s`, contains `S` samples per channel and the requested lag is `d`, the new recording has `S − |d|` complete pairs. It must contain at least one pair. At output sample `t` it uses source left sample `s+t+max(0,−d)` and source right sample `s+t+max(0,d)`. This trims one end of each channel. It never reads outside the selection or inserts silence. The [worked example](channels-guide.md#apply-a-measured-delay) corrects a timing error and a polarity reversal.

Use the same time and correction options with `--inspect` to check `aligned_audio`. The plan gives the two absolute source start samples, overlap length, PCM32 byte counts and container choice. The field is null for recordings with no usable channel pair. The actual export uses the original sample rate, discards metadata by default and writes RIFF or RF64 according to the resulting size. [Copied markers](cues.md#copying-markers) follow the left channel. Every input integer code is exactly representable in PCM32. Reversing −1 full scale creates +1, which saturates to 2,147,483,647. The summary counts those samples.

An aligned copy requires one fixed offset. No timing estimate is applied automatically. The selected signal, plots and all tables in that run still measure the original recording. To check the result, run `--delay` on the new WAV and compare related features such as `--stereo`. A varying lag can indicate clock drift or movement, which a fixed correction cannot remove.

## Choose a range using noisy examples

Run `make delay-sweep` or `python3 tools/delay_sweep.py ./sweepglass --csv`. The experiment synthesizes 48 independent stereo frames per condition at 48 kHz. True lags are ±3, ±7 and ±12 samples. Half the right channels are inverted. Independent noise is added to each channel at the stated signal-to-noise ratio. Separate controls include opposite DC offsets near the PCM rails, a repeating signal, unrelated channels and delays outside the search range.

For a search radius of 12 samples the following counts out of 48 recovered **both** the exact delay and the correct polarity.

| Window | +6 dB | 0 dB | −6 dB | −12 dB |
| ---: | ---: | ---: | ---: | ---: |
| 64 | 48 | 45 | 19 | 4 |
| 512 | 48 | 48 | 48 | 6 |
| 4,096 | 48 | 48 | 48 | 42 |

For the last condition, widening the search to ±2,048 samples reduced the count from 42 to 29. Searching farther gives unrelated fluctuations more opportunities to win. Use a plausible range that still contains the expected delay. A longer window helps in this stationary broadband example. In real recordings the timing may change within the window.

A repeating pattern produced another failure mode. With a 4,096-sample window and full search, the median absolute correlation was 0.9991, yet just 26 of 48 delays matched the exact offset. All 48 matched modulo the 16-sample period. The median gap between the two strongest scores was 0.0021. Check several frames and look for nonrepeating transients. No single score or gap guarantees correctness.

The script checks 864 short-frame results against direct integer dot products. It reports the noisy accuracy counts descriptively. The output columns count all trials, the subset in range and the exact successes. The margin is the absolute winning score less the runner-up. Empty truth fields on unrelated signals mean there is no known lag.

## Measure the delay implementation

Version 1.28 places the two normalized real signals in the real and imaginary parts of one zero-padded complex buffer. Conjugate symmetry recovers their cross-products in the FFT's internal order. At the largest window the roots and transform workspace typically use 3 MiB. If a candidate score lies within 64 double-precision epsilons of the 10⁻¹² decision boundary, the implementation repeats the original separate transforms. It then retains an extra 2 MiB at this size for reuse.

To compare against another local build, run `python3 tools/compare_delay.py /path/to/previous/sweepglass ./sweepglass`. It creates 30 seconds of stereo PCM16 at 48 kHz with an inverted 19-sample delay. It runs one warm-up and six alternating trials per version and size, 75% overlap and a ±64-sample search. It checks every lag and the two reported scores. Fixture generation and CSV verification are outside the timed regions.

| Window | Matched lags | v1.27 wall median | v1.28 wall median | v1.27 CPU median | v1.28 CPU median |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 2,048 | 2,809 | 1.1296 s | 0.9920 s | 0.7059 s | 0.4773 s |
| 65,536 | 84 | 1.7015 s | 1.0223 s | 1.1564 s | 0.7175 s |

The largest absolute score difference was 2.22 × 10⁻¹⁶. Both binaries used GCC 14.2 with `-O3` on the same shared Linux x86-64 host. Wall time includes waiting for other work on the machine. CPU time sums user and system time for each child process. Near the decision boundary an individual frame can cost more than before.
