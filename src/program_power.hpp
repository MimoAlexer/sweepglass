#pragma once

#include "k_weighting.hpp"

#include <cstddef>
#include <vector>

namespace sweepglass {

// One independent K-weighting history per contributing channel. Weights
// multiply powers, so opposing waveforms cannot cancel each other.
class ProgramPower {
public:
    ProgramPower(unsigned rate, const std::vector<double>& weights);

    // One complete normalized sample frame in the original channel order.
    // The caller validates the source. Zero-weight slots are never read.
    long double energy(const double* frame);

private:
    struct Channel {
        std::size_t index;
        long double weight;
        KWeighting filter;
    };
    std::vector<Channel> channels_;
};

}  // namespace sweepglass
