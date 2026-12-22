#pragma once

#include <cstddef>
#include <cstdint>
#include <optional>
#include <vector>

namespace sweepglass {

struct BandSummary {
    std::optional<int> index;  // Base-two fractional octave relative to 1 kHz, absent for DC.
    double center_hz, lower_hz, upper_hz;  // Nominal frequencies, all zero for DC.
    unsigned first_bin, last_bin;         // Inclusive intersection with the selected grid.
    double mean_power, max_power;
    std::uint64_t max_frame;              // First frame attaining the maximum, zero-based.
};

// Whole-bin fractional octave powers. Only occupied bands are retained,
// including a separate DC row when the selection starts at bin zero.
class OctaveBands {
public:
    OctaveBands(unsigned fft, unsigned rate, unsigned first_bin, unsigned last_bin,
                unsigned window, unsigned divisions);
    std::size_t size() const { return bands_.size(); }
    void update(const std::vector<double>& amplitudes);
    std::uint64_t frames() const { return frames_; }
    BandSummary at(std::size_t row) const;

private:
    struct Sum {
        long double value = 0, correction = 0;
        void add(long double x);
    };
    struct Band {
        std::optional<int> index;
        unsigned first, last;
        Sum total{};
        long double maximum = 0;
        std::uint64_t frame = 0;
    };

    unsigned half_, divisions_;
    long double padding_;
    std::uint64_t frames_ = 0;
    std::vector<Band> bands_;
};

}  // namespace sweepglass
