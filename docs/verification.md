# Verify and measure

[Quick start](../README.md) · [Export index](exports.md) · [Options](options.md)

| Command | Check |
| --- | --- |
| `make test` | C++ direct DFT, interpolation, power, tracking, pitch, stereo, waveform and channel meter tests, Python black-box numerical oracle, WAV, PNG and SVG validation, time and frequency selection, simulated write failures and competing writers |
| `make demo` | Regenerate and check the example through the real command |
| `make sweep` | Compare two-chirp tracking across 240 combinations of window, hop, threshold and speed limit |
| `make noise-sweep` | Measure chirp recovery with four background references and four subtraction factors |
| `make peak-sweep` | Compare 384 PCM32 peak estimates with continuous sines and an [ideal 4× grid](channels.md#accuracy-check) |
| `make delay-sweep` | Compare 2,592 stereo lag estimates across noise levels, search limits and window lengths |
| `make compare-windows` | Run the same tracking sweep on a fixed 2,048-point FFT grid |
| `make matrix-interop` | Optional comparison with locally installed NumPy, including forward and inverse FFTs |
| `make feature-interop` | Optional NumPy check of 122,771 Mel, MFCC, slope and acceleration values across nine archives |
| `make matrix-bench` | Compare file sizes and write times for spectrum CSV and both NPY formats |
| `make bench` | Time a dense spectrum export and complete processes on a 60-second stereo 48 kHz PCM16 fixture |
| `make loudness-interop` | Optional FFmpeg comparison of window levels, integrated loudness and all normalized 5.1 samples |
| `make cue-interop` | Optional local FFprobe check of WAV marker IDs, positions and clip lengths |
| `make midi-interop` | Optional independent MIDI reading at four tempos, with a local JDK 11 or newer |
| `make float-interop` | Optional local FFmpeg check of normalized 32-bit and 64-bit float RIFF and RF64 inputs |
| `make interop` | Optional local FFmpeg check of RIFF and RF64 pairs, PCM32 words and binary64 export samples. The CLI and other test targets work without FFmpeg. |
| `make release` | Pack a deterministic source ZIP, extract it in a fresh directory, build, run all help examples and bundled guide commands, test and compare the regenerated examples |

For 122,094 spectral measurements, the [matrix benchmark](matrices.md#verification-and-cost) took 12.79 ms to write 976,880 bytes of amplitude data and 84.70 ms to write 7,756,926 bytes of CSV. These are medians of seven local runs including process startup and file I/O. CSV includes time, frequency and dBFS alongside amplitude.

The optional estimator was tested on 585 isolated PCM16 tones at all 13 supported FFT sizes. In these fixtures the worst frequency error was under 0.00183 bins and the worst relative amplitude error was under 0.203%.

The native reference compared 1,012 bins at FFT sizes 16 through 256 against a direct long-double DFT. The maximum absolute amplitude error was 1.11 × 10⁻¹⁶. The largest difference between complex coefficients was 1.46 × 10⁻¹⁶. An independent Python DFT checked 209 bins after WAV decoding with a maximum absolute error of 1.28 × 10⁻¹⁵. The strongest peak in each of 176 rising and falling chirp frames stayed within half a bin of the analytical frequency at its center. These are fixture results. Nearby simultaneous peaks, short events and noise can produce different errors.

On a shared Linux x86-64 machine reporting an AMD EPYC 9V74, GCC 14.2 `-O3`, the v1.50 benchmark used FFT 2048, hop 512 and a −90 dBFS floor where applicable. Five runs after one warm-up gave the following wall times for 60 seconds of stereo PCM16.

| Export | Median | Observed range |
| --- | ---: | ---: |
| Aligned copy, −13 samples | 0.1549 s | 0.1420–0.2992 s |
| Per-channel measurements | 0.3539 s | 0.2594–0.4245 s |
| Peaks | 0.3562 s | 0.2953–0.4111 s |
| Peaks and PNG | 0.4628 s | 0.3303–0.6121 s |
| Peaks and reassigned PNG | 0.6527 s | 0.5352–0.8086 s |
| Peaks and phase | 0.7886 s | 0.6160–1.0760 s |
| Welch PSD | 0.3119 s | 0.3020–0.4476 s |
| Spectral flux and onsets | 0.3704 s | 0.2752–0.4959 s |
| Five harmonic orders at 750 Hz | 0.5196 s | 0.4657–0.5766 s |
| Stereo delay, ±64 samples | 1.1575 s | 0.9208–1.2789 s |
| Band audio from 300 to 1,200 Hz | 0.7943 s | 0.6949–0.9963 s |

These wall times include startup, WAV reading and writing output files. Fixture synthesis is excluded. Performance depends on hardware, load and signal content. A [separate comparison](delay.md#measure-the-delay-implementation) checks the faster v1.28 stereo delay calculation against v1.27.

The v1.7 CSV writer formats each row with round-trip precision and writes it in one operation. In seven alternating measurements against v1.6 after one warm-up, the 122,094-row all-bin export fell from 108.5 ms to 37.3 ms median on the same machine. File size fell from 9,189,502 to 7,756,926 bytes. This comparison used the first 1.25 seconds of the bundled recording, FFT 1024 and hop 80. Run `python3 tools/benchmark.py ./sweepglass --csv-only` to time that case.
