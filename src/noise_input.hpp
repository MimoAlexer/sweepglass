#pragma once

#include "options.hpp"
#include "auxiliary_wave.hpp"
#include "wav.hpp"

#include <optional>
#include <vector>

namespace sweepglass {

// A reference can use the selected input signal or an independently routed
// WAV. Construct before inspection, learn before enabling any target meters.
class NoiseInput {
public:
    NoiseInput(Options& options, WaveReader& input, Channel signal);
    NoiseInput(const NoiseInput&) = delete;
    NoiseInput& operator=(const NoiseInput&) = delete;
    const WaveInfo* external_info() const { return reference_ ? &reference_->info() : nullptr; }
    std::vector<double> learn(const Options& options);

private:
    WaveReader& input_;
    std::optional<AuxiliaryWave> reference_;
    Channel signal_;
};

}  // namespace sweepglass
