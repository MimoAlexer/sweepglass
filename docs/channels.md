# Choosing a channel and interpreting PCM

The channel selector sets the signal for analysis. `--stereo`, [`--delay`](delay.md), `--aligned-audio` and [`--coherence`](coherence.md) use the selected pair. `--channel-stats` and `--true-peaks` measure every channel. These reports work independently of the signal selection. Use `--inspect` to check what the recording declares before choosing a speaker.

## Stored order

Channel numbers start at 1. `mix` averages all channels with equal weights, including any LFE channel. The stereo modes `mid` and `side` need two channels. They use the selected pair to compute `(L+R)/2` and `(L−R)/2`. These simple combinations are useful for detecting cancellation. They do not implement a surround downmix standard.

WAVE_FORMAT_EXTENSIBLE can provide a speaker mask. Each set bit corresponds to a stored channel, in order from the lowest set bit to the highest. Names are case-insensitive. For a mask of 1551 (hexadecimal 60F), the order is FL, FR, FC, LFE, SL, SR. In a recording with just FC, SL and SR, selecting SR would choose channel 3.

| Bit | Name | Position |
| ---: | --- | --- |
| 0 | FL | Front left |
| 1 | FR | Front right |
| 2 | FC | Front center |
| 3 | LFE | Low-frequency effects |
| 4 | BL | Back left |
| 5 | BR | Back right |
| 6 | FLC | Front left of center |
| 7 | FRC | Front right of center |
| 8 | BC | Back center |
| 9 | SL | Side left |
| 10 | SR | Side right |
| 11 | TC | Top center |
| 12 | TFL | Top front left |
| 13 | TFC | Top front center |
| 14 | TFR | Top front right |
| 15 | TBL | Top back left |
| 16 | TBC | Top back center |
| 17 | TBR | Top back right |

An unspecified layout appears as `channel_mask: 0` and `speakers: null` in the inspection JSON. The CLI avoids guessing speaker names. An unknown bit keeps its position in the array as a null entry. Use the numeric channel for such a slot. A nonzero mask must have as many set bits as the recording has channels. Asking for a known speaker missing from that layout is a usage error.

## Ordered pairs

Stereo files default to left channel 1 and right channel 2. For other layouts choose two distinct stored channels with `--pair LEFT,RIGHT`. This is also how to reverse a stereo file. Combine numeric channels and named speakers when useful. For instance, `--pair SR,3` on the [surround example](../examples/surround.wav) selects stored channels 6 and 3. Use `--inspect` to check the resolved numbers. The pair is null if there is no default or explicit pair.

| Choice | Signal |
| --- | --- |
| `--stereo`, `--coherence`, `--delay` | First and second members of the ordered pair |
| `--aligned-audio` | The same two members, with any requested lag and polarity correction applied to this file only |
| `--channel mid`, `--channel side` | Half the sum, half the difference, respectively |
| `--channel mix` | All channels averaged, regardless of the pair |
| `--channel 3`, `--channel FC` | One original channel or speaker, regardless of the pair |
| `--channel-stats` | Every stored channel, in file order |

Reversing a pair exchanges its left and right levels and negates the side signal. A distinct best lag changes sign. The imaginary cross-spectrum changes sign and a nonzero phase generally reverses. Coherence and the mid signal stay the same. The same stored channel cannot appear twice, even if one selector names it by speaker and the other by number.

## Bit depth

`bits_per_sample` describes the stored width, which determines the byte stride. `valid_bits_per_sample` describes the signal precision. Ordinary PCM uses the full width. In extensible integer PCM the valid count can range from 1 through the stored width.

For 20 valid bits in a 24-bit container, each word has four zero low bits. Normalizing the signed stored integer by 2²³ is equivalent to normalizing the original 20-bit value by 2¹⁹. Only the 8-bit container uses unsigned offset binary. Wider words are signed even when they carry eight or fewer valid bits.

The decoder checks low padding bits across every channel of every sample frame it reads. A malformed word reports its absolute sample and one-based channel. A header-only inspection does not validate payload bits. An ordinary frame analysis leaves the unused final tail unread. Requesting channel statistics, a waveform, an envelope or an audio clip includes this tail. All modes skip unselected time ranges. These unused precision bits are separate from the alignment pad after a RIFF chunk with odd byte length.

## Floating-point input

The default input policy accepts integer PCM. Add `--allow-float` for an IEEE float recording. The same flag applies to the main WAV, a comparison `--reference` and an external `--noise-file`. Each may have a different format. All must share a sample rate.

- Accept RIFF or RF64 with format tag 3 or the matching WAVE_FORMAT_EXTENSIBLE IEEE float GUID. The stored and valid widths must both be 32 bits or both be 64 bits. Sample count comes from the data chunk size and block alignment. A `fact` chunk is optional and is skipped.
- In `--inspect`, look for `"encoding": "ieee_float"` in `input` or, for an external reference, `noise_reference`. Integer PCM keeps the original schema. A float file's `valid_bits_per_sample` records the stored width, including sign and exponent.
- The reader checks the bits of every decoded word before evaluating it as a floating-point number. NaNs, infinities and magnitudes above one are errors, even in a channel excluded by the selected mix. Error messages use absolute zero-based sample positions and one-based stored channel numbers. The same range and tail rules as integer padding validation apply.
- Binary32 widens exactly to double. Binary64 uses the original value. No normalization, hard clipping or integer conversion precedes analysis. Very small values are valid. Squared magnitudes or products that fall below the available numerical range can round to zero.
- The normalized rails are exactly −1 and +1. Both signs of zero count as silence. In a PCM32 WAV export, rounding uses the nearest code with ties away from zero, saturated to the signed range. The largest positive code is one step below +1.

In the [stereo example](../examples/floating.wav), a carrier of amplitude 0.5 at 2,048 Hz appears in both channels. A 512 Hz tone of amplitude 2⁻³⁴ has opposite signs. Subtracting the channels and dividing by two removes the carrier. Each sample of the [measured side signal](../examples/float-side.csv) rounds to code zero in the [mono export](../examples/float-side.wav). The measurement describes the input signal before export.

## Floating-point output

For a level-adjusted copy, use [loudness normalization](audio-guide.md#normalize-a-recording). It supports mono, selected stereo and speaker-masked program outputs.

`--float-audio FILE` streams one normalized binary64 value per real sample of the selected signal. Use a direct channel selection for a sample-preserving copy. An arithmetic mix, mid or side operation may round to the nearest double before export. For integer inputs every original channel value is exactly representable in a double. The selected range and optional marker handling are the same as for `--audio`.

The output uses WAVE format 3, an 18-byte `fmt ` chunk and a `fact` chunk with a four-byte sample count. Above 4,294,967,295 frames the count field holds that maximum and the RF64 `ds64` chunk carries the exact total. The data payload is always eight bytes per sample. The base RIFF header is 58 bytes and RF64 adds 36 bytes. For copied markers add the planned cue metadata size. Generated markers reserve space in the size estimate and patch the header when the actual count is known.

Use `float_audio.fits_limits` in `--inspect` to check that the byte rate and size can be represented. With `--embed-cues`, `file_bytes_upper_bound` gives the maximum final size. An RF64 header reserved for that upper bound is retained even if fewer cues would fit in RIFF.

For interchange with software that lacks binary64 WAV support, also save a PCM32 copy with `--audio`. Both outputs can share one decoding pass. The optional `make interop` and `make float-interop` checks decode the binary64 outputs with a local FFmpeg and compare all words against the known source samples.

## Channel measurements

`--channel-stats` measures each original channel before any mixing, windowing or padding. Every sample in the selected interval contributes exactly once. It needs fixed storage per stored channel. Requested alone, it skips all frame transforms. The CSV uses normalized amplitudes and zero-based indices into the original recording.

| Field | Interpretation |
| --- | --- |
| `channel`, `speaker` | One-based stored channel and the declared speaker name when known |
| `start_sample`, `end_sample_exclusive`, `samples` | Inclusive start, exclusive end and number of sample frames |
| `minimum`, `maximum` | Most negative and most positive signed values observed |
| `dc_offset` | Arithmetic mean |
| `rms`, `rms_dbfs` | Square root of mean square, including DC, in linear units and dBFS |
| `ac_rms` | RMS after subtracting the channel mean, using the full population |
| `peak`, `peak_dbfs`, `peak_sample` | Largest absolute sample, its level and the first index at that magnitude |
| `crest_db` | 20 log₁₀(peak / RMS), blank for silence |
| `zero_samples` | Exact digital zeros |
| `negative_rail_samples`, `positive_rail_samples` | Samples equal to the lower or upper rail of the selected encoding |
| `longest_rail_run` | Longest uninterrupted sequence at the same digital limit, zero if neither limit occurs |

For integer precision `B`, the negative rail is −1 and the positive rail is 1 − 2⁽¹⁻ᴮ⁾. For example, 16-bit PCM reaches −32,768 and +32,767. The unusual one-bit case has codes −1 and zero, so a zero counts as both silence and the positive limit. Opposite limits start separate runs. A DC-only channel has zero AC RMS. A silent channel has `-inf` for both dBFS fields and reports the selection start as its first peak.

The meter uses a compensated sum for DC and an online centered second moment for AC energy. This avoids subtracting two nearly equal powers when the signal is quiet on top of a large DC offset. Digital rails describe stored samples. They cannot identify inter-sample peaks or prove a recording clipped before conversion.

## Intersample peaks

`--true-peaks FILE` estimates the largest absolute waveform value on a grid of four points per original sample interval. It visits every stored channel in the selection, including quiet speakers and the final partial FFT window. Like `--channel-stats`, this measurement ignores mixing, channel selection and spectral settings. It uses bounded storage per channel. `--inspect` lists the row count in `csv.true_peak_rows`.

| Columns | Meaning |
| --- | --- |
| `channel`, `speaker`, `start_sample`, `end_sample_exclusive`, `samples` | Same channel and bounds as the channel report |
| `sample_peak`, `sample_peak_dbfs`, `sample_peak_sample` | Largest stored magnitude, its dBFS level and first sample index |
| `true_peak`, `true_peak_dbtp` | Largest four-times grid magnitude and 20 log₁₀ of that magnitude |
| `true_peak_sample`, `true_peak_quarter` | Position in the source, equal to the sample index plus the quarter field divided by 4 |
| `true_peak_time_s` | Same position in absolute seconds, rounded to 12 decimal places |
| `over_full_scale` | 1 if the estimated magnitude strictly exceeds 1, otherwise 0 |

Every integer sample participates unchanged. For each intermediate position `i + q/4`, with `q` equal to 1, 2 or 3, the meter uses 32 taps on indices `i + k`, where `k` runs from −15 to 16. Set `d = k − q/4`. The kernel is

```text
sin(πd)/(πd) × [0.42 + 0.5 cos(πd/16) + 0.08 cos(πd/8)]
```

Normalize each phase to unit DC gain. Hold endpoint values wherever taps fall outside the selection. Evaluate only between the first and last actual sample. A single-sample recording has no intermediate positions. Exact ties favor the first position. Silence gives zero, −inf dB and the selection start.

This is a finite Blackman-windowed sinc estimate. Its peak can miss the continuous maximum, and energy near Nyquist may be attenuated. A value above full scale indicates possible overload during reconstruction. It cannot establish that a playback device clipped. [Try a 12 kHz tone](channels-guide.md#find-peaks-between-samples).

### Accuracy check

`make peak-sweep` generates 384 faded PCM32 sines at 48 kHz. It measures the largest absolute error over 32 initial phases at each of 12 frequencies. The last column isolates interpolation error by comparing with the analytical sine at the same quarter-sample positions. The other columns include the effect of timing resolution.

| Hz | Stored vs continuous, dB | Estimate vs continuous, dB | Estimate vs ideal 4×, dB |
| ---: | ---: | ---: | ---: |
| 1,000 | 0.018617 | 0.000222 | 0.000222 |
| 12,000 | 3.010300 | 0.168354 | 0.000444 |
| 16,000 | 1.249387 | 0.301124 | 0.000593 |
| 18,000 | 0.687693 | 0.040348 | 0.002886 |
| 20,000 | 0.301124 | 0.021873 | 0.006129 |
| 21,000 | 0.168521 | 0.126646 | 0.126646 |

These measurements describe the generated tones. They do not bound errors for arbitrary recordings.

## Audio output

`--audio FILE` writes the selected signal before any window, FFT or frequency selection. The time bounds and channel selector determine the audio. Every real sample in the range appears once. The output preserves the input rate, omits padding samples and starts at zero. By default it contains the new WAV format and audio data, with a size chunk if RF64 is needed. Use [marker copying](cues.md#copying-markers) to keep selected cue IDs. No gain adjustment, dither, fades or resampling are applied.

Values are scaled by 2³¹, rounded to the nearest integer with ties away from zero, then limited to the signed 32-bit range. A single original channel from any supported bit depth is exactly representable. A mean or stereo combination can land between integer codes. In the extreme case of opposite signed 32-bit limits, a positive side signal can round one count past the maximum, so the writer saturates it at 2,147,483,647.

`--inspect` reports the size of this optional export under `audio`. For N samples the payload is 4N bytes. Without marker data, the header is 44 bytes through 1,073,741,814 samples and 80 bytes for RF64 above that point. The container depends on the output length, so a short selection from an RF64 input produces a RIFF file. A byte rate above the unsigned 32-bit field or a total file size beyond the signed 64-bit offset limit makes `audio.fits_limits` false. In that case the file sizes and container are null. Other exports still work. The planner does not check available disk space.

## Waveform columns

`--waveform` and `--envelope` share the unwindowed samples of the selected signal. The waveform SVG uses a linear signed scale for the upper panel and a linear RMS scale for the lower panel. Sample magnitudes are normalized to full scale. Local RMS includes DC. The mean trace can help distinguish offset from fluctuations. With one sample per column the minimum, maximum and mean coincide.

The CSV starts at column zero. Each row covers `[start_sample, end_sample_exclusive)` in absolute sample indices. `samples` gives the number of contributing values. `minimum` and `maximum` are signed extrema. `minimum_sample` and `maximum_sample` give the first absolute sample indices attaining each value. `dc_offset` and `rms` are the mean and root mean square for that interval.

For a selection of N real samples, the actual width W is the smaller of N and `--columns`. The relative sample index i goes to column floor(iW/N). Column k begins at the first integer at least kN/W and ends just before the first integer at least (k+1)N/W. This partition is gap-free. Any two column lengths differ by at most one sample. The displayed steps span their actual intervals. The chart starts at elapsed time zero, and the header identifies the exact original sample range.

These columns summarize sample ranges. They preserve extreme samples but discard the order of the other samples within each column. Use the original audio to hear the signal or the spectrogram to identify changes in frequency. An FFT overlap, a short padded window or a truncated final frame does not change the waveform.
