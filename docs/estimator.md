# Three-bin frequency and amplitude estimation

For an isolated sinusoid between two FFT bins, the peak bin gives a quantized frequency. Its measured magnitude also drops as the tone moves away from the bin center. A periodic Hann window has a known response, so three neighboring magnitudes can estimate both effects without increasing the FFT size.

## Calculation

First assume equal window and transform lengths. Let `k` be the peak bin of an `N`-point frame, `C` the center magnitude, and `l` and `r` the left and right linear magnitudes divided by `C`. Use the same interior one-sided normalization on all three bins. For a single complex tone, its response is the finite DFT of a rectangular window shifted by the tone frequency, minus half of each adjacent shift after coherent-gain correction. Taking ratios cancels the common scale and phase.

With `h = π/N`, `s = sin(2h)`, `c = cos(2h)`, offset `d` in bins and `z = tan(hd)`, the neighboring magnitudes obey

```text
r (s − z c) = s (1 + z²)/2 + z
l (s + z c) = s (1 + z²)/2 − z
```

Subtract these equations to obtain the offset. Add them to check the residual against the single-tone model.

```text
D = 2 + c (r + l)
z = s (r − l) / D
d = atan(z) / h
residual = r + l − c (r − l)² / D − (1 + z²)
```

For an accepted offset, the corrected frequency is `(k+d) R / N` at sample rate `R`. Inverting the magnitude of the finite-length Hann response gives

```text
t = h d
A = C [1 − (sin(t)/sin(h))²] [tan(t)/t] [πd/sin(πd)]
```

As `d` approaches zero the response gain approaches one. The implementation uses `A = C` for `|d| < 10⁻⁸`. This avoids a removable singularity.

## When to leave cells empty

The model for a single complex tone is an approximation for a real sinusoid because the mirrored spectrum can overlap the positive-frequency lobe. With equal window and transform lengths, the estimator requires `3 ≤ k ≤ N/2 − 3` and a complete frame. It rejects a nonpositive center, an inconsistent maximum, an absolute residual over 0.01 and a displacement exceeding 0.502 bins. Accepted offsets are limited to ±0.5 bins to allow for small roundoff and image effects around a tie.

The shape threshold is a rejection rule. It is not a confidence interval. More than one tone, an abrupt attack or a fast chirp can pass the test and still bias the estimate. The unmodified measured columns remain available for every row.

## Checks

For an M-sample Hann window zero-padded to N points, the natural interval R/M spans P = N/M grid bins. When P is an integer, use h = π/M and the neighbors at k−P and k+P. Convert the fitted offset d from natural units to display bins by multiplying by P. The endpoint guard becomes 3P. The fit must also be a local maximum at the two immediate grid neighbors. Displacements outside ±0.502 display bins are rejected. The amplitude correction uses the offset converted back to natural units after clamping.

When N/M is fractional, take neighbors at an integer distance nearest P, with ties rounded upward. Their true spacing in natural units is that integer divided by P. Fit the ratio (right − left)/(right + left) to the exact finite Hann response using a bounded search. Check the predicted side sum divided by the center independently to within 0.01. The guard rounds 3P upward. The same ±0.502 gate and ±0.5 clamp still apply.

The additional tests cover 154 analytic projections and 210 real tones, including 400/512, 480/512 and 1,102/2,048 sample grids. With GCC on x86-64 the largest observed real-tone errors were 0.00288 display bins and 0.149% in amplitude. Close interfering tones and real-signal mirror leakage can invalidate the model.

The native suite also checks 42 analytic and 255 real projections through 4,096× zero-padding. At very dense grids the mirrored component of a real tone near a frequency endpoint can move the measured maximum away from the isolated-tone fit. In that case a blank estimate is intentional.

Run `make test`. The native suite evaluates finite-length complex projections and 585 quantized real tones at FFT sizes 16 through 65,536. The CLI tests synthesize separate WAVs at different phases, levels and rates. They check exact-center values, the guard bins, a deliberately broad lobe, cropped-band neighbors, and the original PNG and CSV outputs. The small example in `examples/fractional.csv` comes from the bundled 997.3 Hz tone and can be regenerated with `make demo`.
