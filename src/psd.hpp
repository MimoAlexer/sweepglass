#pragma once

#include <cstdint>
#include <cstddef>
#include <vector>

namespace sweepglass {

struct PsdBin {
    double mean_power;    // Mean-square contribution, averaged over all frames.
    double psd_per_hz;    // One-sided power density per Hz.
    double psd_dbfs_hz;   // 10*log10(psd_per_hz), or negative infinity at zero.
    double max_amplitude;
    std::uint64_t max_frame;  // Earliest maximum, zero-based.
};

// Streaming Welch average of periodic-Hann spectra. Each input is the full
// one-sided amplitude vector, but storage covers only [first_bin, last_bin].
class Welch {
public:
    Welch(unsigned fft, unsigned rate, unsigned first_bin, unsigned last_bin, unsigned window = 0);
    void update(const std::vector<double>& amplitudes);
    std::uint64_t frames() const { return frames_; }
    PsdBin at(unsigned absolute_bin) const;
    // RMS of coherent amplitudes across all frames, including silence.
    // This has the original amplitude scale, independent of grid padding.
    double rms_amplitude(unsigned absolute_bin) const;

private:
    struct Accumulator {
        long double sum = 0, correction = 0;
        double maximum = 0;
        std::uint64_t frame = 0;
    };

    const Accumulator& accumulator(unsigned absolute_bin) const;

    unsigned half_, first_, last_;
    double bin_hz_;
    long double padding_;
    std::uint64_t frames_ = 0;
    std::vector<Accumulator> bins_;
};

}  // namespace sweepglass
