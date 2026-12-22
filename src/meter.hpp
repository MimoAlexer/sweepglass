#pragma once

#include <cstdint>

namespace sweepglass {

struct ChannelStats {
    std::uint64_t samples, peak_index, zero_samples, negative_rail_samples,
                  positive_rail_samples, longest_rail_run;
    double minimum, maximum, dc_offset, rms, ac_rms, peak;
};

// One channel of normalized audio, in sample order. A snapshot is
// relative to the first add() and leaves the meter ready for more samples.
class ChannelMeter {
public:
    // Float inputs and derived signals can reach the symmetric +1 endpoint.
    ChannelMeter() = default;
    explicit ChannelMeter(unsigned valid_bits);
    void add(double sample);
    ChannelStats result() const;  // All zero before the first sample.

private:
    ChannelStats stats_{};
    double positive_rail_ = 1, previous_ = 0;
    std::uint64_t run_ = 0;
    long double sum_ = 0, sum_error_ = 0;
    long double mean_ = 0, mean_error_ = 0;
    long double m2_ = 0, m2_error_ = 0;
};

}  // namespace sweepglass
