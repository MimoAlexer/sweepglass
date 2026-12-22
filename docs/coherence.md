# Stereo coherence and phase

The `--coherence` table describes how the two original channels relate at each frequency, over the selected time range. It uses all analysis frames, including silence. It shares the time grid, periodic Hann window and frequency selection of `--psd`. L and R follow the [ordered pair](channels.md#ordered-pairs), which defaults to channels 1 and 2 on stereo recordings. No gain matching or DC removal is applied.

## Interpreting the table

Read the left and right power densities first. A high coherence value in an essentially silent bin can be meaningless. The coherence column measures how consistently the complex Fourier coefficients are related. It can be near one for a quiet copy, a polarity reversal or a repeatable delay. A changing relationship can drive coherence down despite strong power on both sides.

Phase is the right channel's angle relative to the left. A right-channel lag of a quarter of a cycle gives −90°. At 1,024 Hz this could correspond to 0.244 ms. Another whole cycle gives the same angle. One bin alone cannot establish a unique delay. The [four-tone fixture](../examples/phase.wav) shows these distinctions in the [example CSV](../examples/coherence.csv).

Use several independent windows to assess a relationship. One frame cannot give a useful coherence estimate. Overlapping windows share samples. More overlapping windows need not represent more independent observations. This output does not include a confidence interval.

## Calculation

For bin k of each frame, take the complex, unscaled DFT coefficients L and R after windowing. Let F be the sample rate, M the Hann length, and U = 3M/8 the sum of squared periodic Hann weights. The factor d is 1 for DC and Nyquist and 2 elsewhere. The four density columns are the real quantities below and the real and imaginary parts of C.

```text
P_L = d × mean(|L|²) / (F U)
P_R = d × mean(|R|²) / (F U)
C   = d × mean(conj(L) × R) / (F U)
coherence = |C|² / (P_L P_R)
phase_deg = arg(C) × 180 / π
```

The implementation uses the equivalent one-sided amplitudes from the packed real FFT. It accumulates the four sums with compensation and stores only the requested bins plus two numerical references. The ratios cancel the shared normalization. Coherence is limited to [0, 1] after rounding. Exact negative real cross-spectra use +180°.

## Empty fields

Both power columns and both parts of the cross-spectrum are always present. The `coherence` and `phase_deg` columns can be empty.

- For each channel, the reference is the sum across frames of the squared largest one-sided amplitude in that frame, including bins outside the reported range. A bin whose summed squared amplitudes are at or below τ² times that reference is unresolved. If either channel is unresolved, both derived fields stay empty.
- Coherence also stays empty with fewer than two frames. Phase can still be measured on a single frame.
- Phase stays empty when |C| ≤ τ √(P_L P_R). If the imaginary component is at most τ |C| in magnitude, the angle is reported as 0° or 180°.

Here τ is 256 times binary64 machine epsilon. These checks guard against numerical residue. The acoustic noise floor must be assessed separately.
