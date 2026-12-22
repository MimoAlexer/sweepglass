# Levels and power by frequency

[Quick start](../README.md) · [Export index](exports.md) · [Options](options.md) · [Verification](verification.md)

Run the commands from the extracted project directory. Choose new filenames for repeated runs or use `--force` to replace existing regular outputs.

- [Measure loudness over time](#measure-loudness-over-time)
- [Measure a multichannel recording](#measure-a-multichannel-recording)
- [Compare quiet and loud passages](#compare-quiet-and-loud-passages)
- [Plan a level change](#plan-a-level-change)
- [Measure energy and frequency content](#measure-energy-and-frequency-content)
- [Compare average power by frequency](#compare-average-power-by-frequency)
- [Compare Mel filter powers](#compare-mel-filter-powers)
- [Summarize the spectral shape](#summarize-the-spectral-shape)
- [Follow changes in the coefficients](#follow-changes-in-the-coefficients)
- [Save a feature matrix](#save-a-feature-matrix)
- [Compare octave bands](#compare-octave-bands)
- [Read an octave band chart](#read-an-octave-band-chart)

## Measure loudness over time

Use a gated recording level to compare clips, or follow the 400 ms and three-second readings to find short bursts and longer changes.

```sh
./sweepglass examples/calls.wav --loudness loudness.json \
  --loudness-history loudness.csv
```

| Reading from the [6.4-second example](../examples/loudness.json) | LUFS |
| --- | ---: |
| Integrated | −6.89 |
| Maximum over 400 ms | −3.98 |
| Maximum over 3 s | −5.18 |

The [history](../examples/loudness.csv) has 64 rows, one per complete tenth of a second. The first momentary reading appears at 0.4 seconds and the first short-term reading at 3 seconds. Use the [loudness guide](loudness.md) for the gates, time boundaries and channel selection.

## Measure a multichannel recording

The [six-channel example](../examples/program.wav) has opposite-polarity front speakers at 1 kHz and sides at 500 Hz. The subwoofer carries a louder 50 Hz tone.

```sh
./sweepglass examples/program.wav --loudness-mode program --loudness program.json
./sweepglass examples/program.wav --loudness-mode pair --pair FL,FR --loudness front.json
./sweepglass examples/program.wav --channel mid --pair FL,FR --loudness folded.json
```

| Measurement | Integrated reading | What contributes |
| --- | ---: | --- |
| [5.1 program](../examples/program.json) | −10.84 LUFS | Fronts at weight 1 and sides at 1.41. LFE is excluded. |
| [Front pair](../examples/front.json) | −11.99 LUFS | Left and right powers add independently. |
| [Front mono mix](../examples/folded.json) | null | The two waveforms cancel before measurement. |

Use [the channel weights](loudness.md#which-signal-is-measured) to check which speakers a program includes. The same settings apply to the history CSV.

## Compare quiet and loud passages

The [40-second recording](../examples/dynamics.wav) contains two crescendos, a pause and quiet sections. Check how far the level moves between the quieter and louder passages.

```sh
./sweepglass examples/dynamics.wav --loudness-range --loudness dynamics.json \
  --loudness-plot dynamics.svg
```

![Momentary and short-term levels during two crescendos and a five-second pause](../examples/dynamics.svg)

After the tone stops at 25 seconds, the teal 400 ms reading falls first. The gold three-second curve retains the sound for longer. Read the [timeline guide](loudness.md#read-the-timeline) for timing and display limits.

In the [report](../examples/dynamics.json), 28 of 38 three-second windows pass both gates. The 10th percentile is −33.12 LUFS, the 95th is −12.45 LUFS and the **range is 20.67 LU**. The integrated reading is −16.34 LUFS. Its gate operates on shorter windows. See [the range calculation](loudness.md#loudness-range) for exact timing, interpolation and empty results.

## Plan a level change

```sh
./sweepglass examples/dynamics.wav --target-lufs -23 --ceiling-dbtp -2 --loudness gain.json
./sweepglass examples/program.wav --loudness-mode program --target-lufs -4 --loudness capped.json
```

The [first plan](../examples/gain.json) recommends −6.66 dB to reach −23 LUFS. The [5.1 plan](../examples/capped.json) requests +6.84 dB but the subwoofer leaves only +5.02 dB before the default −1 dBTP ceiling. The predicted level is −5.81 LUFS. See [how the plan selects a gain](loudness.md#plan-a-constant-gain).

## Measure energy and frequency content

```sh
./sweepglass examples/calls.wav --fft 1024 --hop 80 --features levels.csv
./sweepglass examples/calls.wav --fft 1024 --hop 80 --min-hz 1000 --features upper.csv
```

Each row describes a frame, including silent frames. At 0.352 s the two reference tones are both present. The higher band excludes the 750 Hz tone. The two sample-domain measurements remain unchanged.

| Frame 64 | RMS | Sample peak | Band power | Centroid | 85% rolloff |
| --- | ---: | ---: | ---: | ---: | ---: |
| Full spectrum | 0.395288 | 0.537689 | 0.156253 | 1,050 Hz | 2,250 Hz |
| 1,000 Hz and up | 0.395288 | 0.537689 | 0.031250 | 2,250 Hz | 2,265.625 Hz |

The table begins with `frame,start_sample,time_s,valid_samples`. The next columns use the selected channel or mix.

| Column | Definition |
| --- | --- |
| `rms`, `peak` | Linear RMS and maximum absolute value of the valid, unwindowed samples. Excludes padding. |
| `band_power` | Sum of selected one-sided Hann bin powers in squared full-scale units. |
| `centroid_hz` | Bin frequency averaged with power weights. |
| `bandwidth_hz` | Power-weighted population standard deviation around the centroid. |
| `rolloff_hz` | Lowest bin center at which cumulative power reaches 85% of band power. |
| `flatness` | Geometric mean divided by arithmetic mean of the selected bin powers. Ranges from 0 to 1. An exact zero bin makes this 0 when the band has positive power. |

For measured amplitude `A`, window length `M` and FFT size `N`, each interior bin contributes `(M/N) A²/3` and each endpoint contributes twice that. Parseval's identity and the periodic Hann energy `3M/8` give full-band power `sum(w²x²)/sum(w²)`. Because this is a weighted measure, it may differ from `rms²`. The last four columns are blank for a zero-power band. The dB floor, peak count and display options never remove energy from these calculations.

## Compare average power by frequency

```sh
./sweepglass examples/calls.wav --fft 1024 --hop 80 --start-s .15 --end-s .85 \
  --min-hz 734.375 --max-hz 765.625 --psd tone-psd.csv
```

The [three output rows](../examples/tone-psd.csv) summarize 128 windows of the 750 Hz reference tone. The center bin and its two Hann neighbors together contain approximately 0.1250023 mean-square units. A sine with peak amplitude 0.5 has mean square 0.125.

Each row gives the mean power spectral density in squared full-scale units per Hz. Multiply `psd_per_hz` by `bin_width_hz` and sum the rows to recover mean power in the band. The table also records the highest measured amplitude in each bin and the first frame where it occurred. See [Welch normalization and field definitions](psd.md).

## Compare Mel filter powers

Use overlapping bands to follow how the balance between low and high frequencies changes from frame to frame.

```sh
./sweepglass examples/calls.wav --fft 1024 --hop 512 --mel-bands 12 --end-sample 8192 \
  --mel mel.csv
```

The [table](../examples/mel.csv) contains 15 frames and 12 rows per frame. In frame 5 at 0.192 seconds, bands 2 and 3 share the 750 Hz tone. Their powers add up to approximately 0.125. Bands 6 and 7 similarly recover 0.03125 for the 2,250 Hz tone. The band numbers start at zero.

See [filter weights and resolution](mel.md) for how to interpret empty bands and endpoint behavior.

## Summarize the spectral shape

```sh
./sweepglass examples/calls.wav --fft 1024 --hop 512 --mel-bands 12 --end-sample 8192 \
  --mfcc mfcc.csv
```

This [coefficient table](../examples/mfcc.csv) has 15 rows, one per frame. With 12 filters and no count override, it keeps all 12 Mel-frequency cepstral coefficients. Frame 5 starts at sample 2,560. Its first three coefficients are −57.26489, 7.55307 and −13.00347.

Use `--mfcc-count 6` to keep only the first six coefficients, or `--mfcc-floor-db -80` to give less weight to quiet bands. See [cepstral coefficients](mel.md#cepstral-coefficients) for normalization and the inverse check.

## Follow changes in the coefficients

These 15 frames include the beginning of the two crossing sweeps.

```sh
./sweepglass examples/calls.wav --fft 1024 --hop 512 --mel-bands 12 --mfcc-count 6 \
  --start-sample 15872 --end-sample 24064 --mfcc-deltas deltas.csv
```

Read the [slopes and accelerations](../examples/deltas.csv) alongside the spectrogram. Each hop covers 32 milliseconds. Frame 5 starts at sample 18,432 and its center is at 1.184 seconds. Its first slope d0 is 0.01090 per hop, with acceleration dd0 of −0.52238 per hop squared. See [temporal differences](mel.md#temporal-differences) for units and edge effects.

## Save a feature matrix

Keep the powers, coefficients and both differences in the same file. The [bundled archive](../examples/features.npz) contains 15 frames and 30 columns for the selection above.

```sh
./sweepglass examples/calls.wav --fft 1024 --hop 512 --mel-bands 12 --mfcc-count 6 \
  --start-sample 15872 --end-sample 24064 --features-npz features.npz
```

If NumPy is installed locally, read the first slope at the center of frame 5.

```python
import json
import numpy as np

with np.load("features.npz", allow_pickle=False) as archive:
    settings = json.loads(archive["metadata"].tobytes())
    first, end = settings["column_ranges"]["delta"]
    delta = archive["features"][:, first:end]
    print(archive["time_s"][5], round(delta[5, 0], 5))
    # 1.184 0.0109
```

See [feature arrays](mel.md#feature-arrays) for shapes, data types and memory use.

## Compare octave bands

```sh
./sweepglass examples/calls.wav --fft 1024 --hop 80 --start-s .15 --end-s .85 \
  --bands-per-octave 3 --bands thirds.csv --psd octave-psd.csv
```

This groups 513 bins into 26 [third-octave rows](../examples/thirds.csv), including a separate DC row. The strongest band contains the 750 Hz tone and both neighboring Hann bins. The 2,250 Hz tone is close to a boundary at 2,244.92 Hz, so its lower neighbor at 2,234.375 Hz falls in the next band down.

| Band center | Included bins | Mean power | RMS level |
| ---: | ---: | ---: | ---: |
| 793.70 Hz | 46–57 | 0.1250023 | −9.03 dBFS |
| 2,000.00 Hz | 115–143 | 0.0052084 | −22.83 dBFS |
| 2,519.84 Hz | 144–181 | 0.0260420 | −15.84 dBFS |

The rows sum to 0.156252673 mean-square units, the same as the Welch table. Use `--bands-per-octave 1` for whole octaves or 6, 12 or 24 for finer groups. The [band guide](bands.md) explains the base-two grid, time of maximum power and limits of whole-bin grouping.

## Read an octave band chart

```sh
./sweepglass examples/calls.wav --fft 1024 --hop 80 --bands-per-octave 6 \
  --min-hz 500 --max-hz 7000 --floor-db -60 --band-plot band-chart.svg --bands band-chart.csv
```

![Teal bars show average power by frequency band. Gold lines mark the strongest frame in each band.](../examples/band-chart.svg)

The band centered at 793.7 Hz has the highest average power at −18.14 dBFS. The strongest single frame occurs in the 4,000 Hz band at 2.322 s, reaching −5.74 dBFS. The [24-row table](../examples/band-chart.csv) gives the exact bins and times. The last center sits above 7,000 Hz because only part of its band falls within the selection.
