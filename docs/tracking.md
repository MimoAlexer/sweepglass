# Tracking peaks

A peak rank changes when two tones trade loudness. Track IDs aim to preserve the same tone across frames. The algorithm is causal and each frame can yield a different number of observations. There is no look-ahead, no pitch model and no promise that a track corresponds to a physical source.

## Association

1. Detect and rank peaks exactly as for `--peaks`. Use the fitted location and corrected amplitude of each valid three-bin estimate. Keep its original values if the estimator declines the fit.
2. Keep up to 16 observations per active track. Fit a line to bin positions against actual frame numbers so a missed frame still advances the time coordinate. Limit the adjustment at the latest observation to half a bin or half the step limit, whichever is smaller.
3. Exclude candidates beyond the allowed physical displacement of `step × (gap + 1)` bins from the most recent measured position. Up to four scaled floating-point epsilons are allowed at the comparison boundary. The fitted velocity supplies a prediction within the cost calculation.
4. Solve a rectangular Hungarian assignment between current observations and prior tracks plus new-ID choices. Every detection is assigned once and each live track gets at most one point. Unmatched tracks age by one frame and expire after `--track-gap` missed frames. IDs for new tracks are allocated in rank order.

Let `g` be the number of missed frames, `s` the step limit, `p` the prior point count, `x` the observed position, `q` the prediction, `x₀` the last observation, and `a` and `a₀` positive amplitudes. The cost is dimensionless.

```text
gate       = s (g + 1)
error      = |x − q| / gate
travel     = |x − x₀| / gate
level      = min(1, |log₂(a / a₀)| / 4)
penalty    = [0.01 (level + g) + 2 / (1 + p)] / max(1, s)
match cost = 0.55 error + 0.45 error² + 0.05 travel + penalty
new ID     = 2.25
```

The prediction term favors a steady direction through a crossing. The inverse-count term reduces the chance that a transient side lobe takes over a long track. A newly observed line can still link at the full speed limit. Exact assignment ties resolve deterministically by input row and column order. The algorithm holds at most `32 × (12 + 1) = 416` tracks, independent of recording length.

## Displaying trajectories

The optional SVG overlay reuses the same detections and assignments as the track table, including the refined frequency and amplitude when a fit succeeds. A visible observation falls inside the displayed frequency edges. This excludes DC on log plots. A gap or a hidden observation starts a new subpath when the track next appears. An isolated visible point is drawn as a dot.

Only IDs with at least three visible hits qualify. For H visible observations of amplitudes A, the score is `H × sum(A²)`. This gives the same order as `H × RMS(A)`. Exact ties prefer the longer track, then the smaller ID. The legend displays up to six IDs in score order.

SVG vertices use the original frame and bin centers. The horizontal position of frame j is `(j + 0.5) / frames` of the plot width. Vertical position comes from the same linear or logarithmic axis as the labels, allowing fractional bins. A one-bin selection places every observation in the center.

For long recordings, each 1,152-unit plot is divided into 1,152 equal time intervals. Within an interval the renderer keeps each track's first, lowest, highest and last observations in chronological order. This limits the SVG to 4,608 vertices per track without drawing a line across silence. A gap narrower than a display unit can be hard to see. A subpixel run can disappear entirely. Use the CSV when you need every point.

Each retained SVG path carries `data-track-id` and `data-hits`. The latter is the full visible hit count before thinning. The raster, peak CSV, track CSV and all other analyses are unchanged by the overlay.

## Reproducing the sweep

Run `make sweep` or save individual scores with

```sh
python3 tools/tracking_sweep.py ./sweepglass --csv > tracking-sweep.csv
```

The script analyzes the crossing scene from 1.15 to 3.35 seconds using `--top 2 --track-gap 8`. It varies hop among 64, 80, 128, 160 and 256 samples, threshold among −16, −20 and −35 dBFS, and speed among 1.5, 2, 3 and 4 bins per hop. This gives 60 combinations for each FFT size.

Initial IDs are identified by frequency order. Both must return within one bin of their expected frequencies at the first and last frames. For each ID at least 95% of the unambiguous frames must match its analytical frequency within one bin. A frame is scored when the two instantaneous frequencies are separated by at least four bins and by at least the sum of their sweeps over one window. The central unresolved interval is excluded from this coverage metric.

| FFT | Window at 16 kHz | Cases retaining both IDs |
| ---: | ---: | ---: |
| 256 | 16 ms | 60 / 60 |
| 512 | 32 ms | 57 / 60 |
| 1024 | 64 ms | 44 / 60 |
| 2048 | 128 ms | 4 / 60 |

These counts describe the bundled fixture and settings. Fast chirps cover more bins within a long window, which can split the lobe or suppress the weaker line altogether. The shorter window helps on these sweeps. Closely spaced stationary tones may benefit from the frequency resolution of a longer window.

## Holding the FFT grid fixed

`make compare-windows` repeats the same 240 cases on a 2,048-point transform. The frequency grid stays at 7.8125 Hz per bin. Here the one-bin error tolerance and the track speed limits use that fixed grid. The separation criterion uses the larger of four **natural** Hann intervals (four times the rate divided by the window length) and the combined sweeps over the window.

| Hann samples | Duration | FFT | Cases retaining both IDs |
| ---: | ---: | ---: | ---: |
| 256 | 16 ms | 2048 | 20 / 60 |
| 512 | 32 ms | 2048 | 25 / 60 |
| 1024 | 64 ms | 2048 | 18 / 60 |
| 2048 | 128 ms | 2048 | 4 / 60 |

Comparing the two sweeps requires care. For a 256-sample unpadded FFT the step limit of two bins allows 125 Hz per hop. On a 2,048-point grid the same setting allows only 15.625 Hz. A chirp crossing more than this distance per hop must lose its ID, regardless of how accurately its peaks are detected. Change `--track-step` to match the expected speed. The [padded example](../examples/padded.svg) uses a 64-sample hop and a four-bin limit.

The primary demo additionally checks every observed point in its specific 512-sample configuration, including points near the crossing. A separate 1,024-sample regression checks the return of both lasting IDs after a two-frame side lobe.
