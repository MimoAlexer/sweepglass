#pragma once

#include "noise_profile.hpp"

#include <cstdint>
#include <optional>
#include <vector>

namespace sweepglass {

// Per-bin median of at most 31 consecutive block means. Earlier blocks
// take the remainder frames, so every observation belongs to one block.
class RobustNoise {
public:
    RobustNoise(unsigned fft, unsigned window, std::uint64_t frames);
    static unsigned blocks(std::uint64_t frames);
    void observe(const std::vector<double>& amplitudes);
    // Same units as NoiseProfile::raw_power(), without bias correction.
    // Requires exactly the number of frames specified at construction.
    std::vector<double> raw_power() const;

private:
    static constexpr unsigned limit = 31;
    unsigned fft_, window_, groups_, extra_;
    std::uint64_t base_;
    std::optional<NoiseProfile> current_;
    std::vector<std::vector<double>> means_;
};

}  // namespace sweepglass
