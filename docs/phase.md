# Using phase to measure frequency

Use `--phase` with `--peaks`, `--spectrum` or both. It appends two fields to each row. Adding `--refine` preserves all three existing tone estimate columns before the phase columns. An optional [`prominence_db`](peaks.md) field comes last in the peak table.

| Field | Meaning |
| --- | --- |
| `phase_rad` | Argument of the current complex coefficient, in radians in (−π, π]. The origin for the transform is the first sample in the frame. |
| `instant_hz` | Frequency in Hz inferred from the phase advance at this bin between the previous and current frames. |

## Read the example

The [sample table](../examples/phase-peaks.csv) is for a [997.3 Hz sine](../examples/fractional.wav) sampled at 16 kHz. A 256-sample window places it nearest bin 16 at 1,000 Hz. The hop is 64 samples, or 4 ms. At the bin center, each hop advances exactly four cycles. The observed phase instead falls from about −1.70651 to −1.77437 radians. The residual is about −0.06786 radians, or −2.70 Hz over that interval. The result is 997.30 Hz.

The first row has no prior frame and leaves `instant_hz` empty. On row 1, `time_s` is 0.012 s, the usual center of this window. For a steadily changing tone the estimate belongs approximately halfway between frame centers, 0.010 s in this case. A smaller hop shortens this measurement interval.

## Conventions

Let `M` denote the periodic Hann length, `N` the FFT length, `H` the hop, `R` the sample rate and `s` the start sample. For bin `k`, Sweepglass uses a negative-exponent forward DFT. Positive amplitude scaling does not change its argument.

```text
C(k,s) = scale(k) × Σ x[s+n] × (1 − cos(2πn/M))/2 × exp(−2πi·k·n/N)
                    n = 0 ... M−1
φ(k,s) = arg C(k,s)
δ      = wrap(φ(k,s) − φ(k,s−H) − 2πkH/N)
f      = kR/N + δR/(2πH)
```

The transform uses zero padding after the real window when `N > M`. The phase calculation follows the same bin across adjacent frames, including frames where the bin was absent from the peaks table. Changing the crop, floor or rank limit cannot change the phase of a retained row. A new time selection starts a fresh history.

`wrap` chooses the shortest turn. The unambiguous offset from the bin center is strictly less than `R/(2H)` in magnitude. Larger offsets alias into that range. A noisy bin, an abrupt transient, two unresolved sources or a change of dominant tone can all produce a plausible but misleading value. Start with an isolated high-amplitude peak and inspect its neighbors. The independent `--refine` estimate uses the current frame's lobe shape and also works on frame 0.

## When a field is empty

- A coefficient with amplitude at or below `256 × double epsilon × largest one-sided amplitude in this frame` has no reliable phase. Both fields are empty and this bin's history is cleared. This includes silence.
- `instant_hz` requires phase at this bin in both adjacent frames. DC and Nyquist coefficients are real, so only their phase can be reported.
- A wrapped residual within 10⁻¹² radians of a half turn is ambiguous. An estimate outside [0, R/2] is also omitted.

These phases refer to the selected signal. For the relative phase of the left and right input channels in degrees, see [stereo coherence](channels-guide.md#compare-stereo-channels-by-frequency).
