# Listening to a frequency band

Start with the spectrogram to identify a frequency range. A narrow horizontal stripe often extends across several adjacent bins. Include those bins when using `--band-audio`. The selected bin centers appear in the `selection` part of the JSON inspection. Both frequency limits are inclusive. A limit halfway between bins retains only the centers on the requested side of it.

Use the raw `--audio` export to hear the selected time and channel at full bandwidth. With `--band-audio` the renderer keeps the chosen complex coefficients, including their phase, and their negative-frequency partners. It handles DC and Nyquist once each. It ignores peak thresholds, track estimates and display scaling. Both exports can run together with the original signal measurements.

## How the waveform is reconstructed

Let the FFT length be N, the Hann length M and the hop H. For a selected input x of L samples, define x as zero outside that interval. The periodic Hann window w has M samples. For each integer j whose window overlaps the selection, starting at jH relative to the selection, Sweepglass computes the following contribution.

```text
windowed[n]     = w[n] × x[jH+n]
contribution[n] = w[n] × IFFT(mask × FFT(windowed))[n]
```

The transform uses N points, appending N−M zeros to each window. The inverse transform includes the 1/N scaling. Its first M samples are multiplied by the synthesis window. The mask is 1 inside the selected bins and their conjugates and 0 elsewhere. For each real output position, the renderer adds all covering contributions and divides by the sum of the corresponding squared Hann weights. The denominator depends only on the position modulo H. Precomputing one denominator per hop phase works when H does not divide N.

Negative window starts provide coverage at the beginning. The last window includes the final sample even if the frame-based analysis stopped earlier. The exported WAV always has exactly L samples. A hop at most M/2 keeps the window coverage away from zero. Without active [noise reduction](noise.md), selecting all bins at 0 dB gain bypasses the transform and gives the same bytes as `--audio`.

For a proper subset of bins or active noise reduction, the planned number of synthesis windows is `floor((M−1)/H) + ceil(L/H)`. Inspection reports this as `band_audio.synthesis_frames`. The value is zero on the full-band bypass. `band_audio.fits_limits` checks both the hop and the PCM32 output limits. The `audio` object gives the byte counts for each requested WAV. Each active synthesis window takes two transforms. Small hops can be expensive, especially with large windows and very short selections. Storage grows with N and stays independent of clip duration.

## What can change the sound

- A tone on an FFT bin spreads across neighboring bins because of the Hann window. The spread covers more bins with extra zero-padding. Keeping just the tallest bin can reduce its level. A wider band is usually more natural.
- A sharp spectral boundary can cause ringing near transients. Zero extension at the crop edges can also affect the first and last window lengths. Include surrounding audio when those edges matter.
- Removing frequencies can increase the peak amplitude. `--band-gain-db` applies a fixed gain before PCM32 rounding. The completion message counts samples whose rounded code would exceed a signed 32-bit integer. Negative gain reduces this risk. There is no automatic normalization.
- A frequency band can contain multiple sources. A selected instrument or call may still share energy with background sounds.

## Residual audio

Use `--residual-audio FILE` with any filtering or noise settings. It can stand alone or accompany the retained signal in `--band-audio`. Both share one synthesis pass. The difference includes anything removed by the frequency selection, noise reduction, gain setting or saturation. With all bins retained at unity gain and no active reduction the residual contains only zeros.

For each selected real sample, form the two integer PCM32 words that `--audio` and `--band-audio` would write. Subtract the latter from the former in a signed 64-bit integer. If this difference lies outside the signed 32-bit range, saturate it and count a clipped residual sample. This count is independent of clipping in the filtered signal.

Add the two exported tracks as signed integers in a wider accumulator. Each sample with an unclipped difference reconstructs the original PCM32 word exactly. Such a guarantee applies to the selected mono conversion. A player with automatic normalization, independent resampling or a gain change can alter the result. Preserve sample alignment and unity gain on both tracks.

The output timing and optional WAV cues match the mono clip, including any final samples beyond the last analysis frame. The `audio` size plan applies to each clip separately. The hop restriction and window counts in `band_audio` apply to residual synthesis.

## Checks you can repeat

`make demo` splits the first second of the example into adjacent low and high bands, verifies the interior tone amplitudes and recombines the files. At unity gain without noise reduction, summing **unclipped** complementary bands reconstructs the input to rounding precision. The demo allows one PCM32 code of error per sample.

`make test` covers all 198 contiguous masks at FFT lengths 16 and 32 using a direct DFT. Complementary masks are checked at every supported FFT length. An independent time-domain cosine sum checks end-to-end WAV output for irregular hops, one-sample inputs, cropped stereo signals, attenuation and clipping.
