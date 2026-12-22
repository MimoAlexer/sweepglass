#pragma once

#include <complex>
#include <cstddef>
#include <optional>
#include <vector>

namespace sweepglass {

struct DelayEstimate {
    unsigned limit;                       // Inclusive search radius, in samples.
    std::optional<int> lag;               // Positive when the right channel is delayed.
    std::optional<double> correlation;    // Signed correlation at the chosen lag.
    std::optional<double> runner_up;      // Largest absolute score at any other lag.
};

// Linear cross-correlation of unwindowed stereo samples. Each channel's
// mean and normalization use the entire valid frame, independent of lag.
class DelayMeter {
public:
    DelayMeter(unsigned window, unsigned max_lag);
    DelayEstimate measure(const std::vector<double>& left, const std::vector<double>& right,
                          std::size_t valid);

private:
    unsigned window_, max_lag_;
    std::vector<std::complex<double>> roots_, work_;
    std::vector<std::complex<double>> separate_;  // Allocated only for borderline tie decisions.
};

}  // namespace sweepglass
