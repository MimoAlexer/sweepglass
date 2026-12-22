#pragma once

#include "options.hpp"
#include "wav.hpp"

#include <cstdint>

namespace sweepglass {

struct Selection {
    std::uint64_t start, samples, frames;
    unsigned first_bin, last_bin;
    unsigned bins() const { return last_bin - first_bin + 1; }

    // Half-open cells between neighboring frame centers, clamped to real audio.
    std::uint64_t boundary(std::uint64_t frame, unsigned window, unsigned hop) const;
};

// Sample interval [start, start + samples), frequency bins [first_bin, last_bin].
Selection select(const Options& options, const WaveInfo& wave);

}  // namespace sweepglass
