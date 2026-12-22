# Choosing which peaks to keep

Use `--floor-db` to impose an absolute signal level. Use `--prominence-db` to require a local peak to stand out from its surroundings. Use `--peak-spacing-hz` to keep closely spaced peaks from filling the result. All three controls apply to the peak table and any track analysis, including overlays on a plot. The spectrogram's pixel values depend on the absolute floor alone.

## Read the numbers first

Start with `--prominence-db 0` and a large enough `--top` to see the competing peaks. The last field of `--peaks` will be `prominence_db`, after optional tone estimates and phase. With spacing alone the schema stays unchanged. The track and full-spectrum schemas stay unchanged in either case.

In [this single-tone example](peaks-guide.md#filter-nearby-peaks) the strongest peak is at 996.09375 Hz. Two of its immediate competitors are 851.5625 Hz and 1,144.53125 Hz. Their distances from that peak are 144.53125 and 148.4375 Hz. A 150 Hz spacing removes both. A farther sidelobe at 785.15625 Hz still passes, but its first-frame prominence is just 20.56 dB. A 30 dB requirement removes it as well.

## How the comparison works

1. Detect positive local maxima on the complete one-sided spectrum. Apply the inclusive amplitude floor and keep candidates whose measured bin centers lie in the requested frequency range.
2. Rank by descending measured amplitude, breaking exact ties by lower bin. Estimate prominence using all bins, including those outside the range and below the floor.
3. Walk the ranked candidates in order. Reject a peak if its prominence is below the requested threshold or if its bin center is too close to an already accepted peak. A rejected peak never blocks another. Stop when `--top` peaks have been accepted or the list is exhausted.
4. Assign fresh ranks and apply optional sub-bin estimation and tracking. The fitted frequencies may be closer together than the spacing limit, since eligibility uses measured bin centers.

For a peak of amplitude `A`, walk each way until the first strictly higher amplitude or the edge of the spectrum. Find the minimum along each walk. Equal heights do not stop the walk. The higher of the two minima sets the base `B`. At DC or Nyquist only one direction exists, so use that minimum. The prominence is `20 log10(A/B)` dB. An exact zero base gives `inf`. For this calculation an endpoint within 64 double-precision epsilons of its neighbor in relative amplitude is treated as equal to that neighbor. The original measured amplitude is always preserved.

Both lower bounds are inclusive. The implementation determines all bases in two linear sweeps using decreasing stacks. It blocks only the bins around accepted centers. The default path maintains the original bounded heap. When filters are enabled the full candidate list may need sorting, costing up to `O(N log N)` time and `O(N)` memory for FFT length `N`.

## Limits

A noise spike can have high prominence when nearby valleys are deep. Begin with an appropriate absolute floor. An isolated sidelobe may also look prominent on a particular FFT grid. Try a second window or compare the full spectrum before interpreting a peak as a separate source. On a chord or at a track crossing, a spacing limit can deliberately suppress one contributor.
