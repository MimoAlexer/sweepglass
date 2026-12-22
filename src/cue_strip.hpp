#pragma once

#include "cue_table.hpp"

#include <cstdint>
#include <vector>

namespace sweepglass {

struct CueGroup {
    std::uint32_t first_id, last_id, first_sample, last_sample;  // Absolute source samples.
    unsigned count, before, after;  // Strictly clipped markers at either edge.
    double fraction;  // Clamped x coordinate of the first marker.
};

class CueStrip {
public:
    static constexpr unsigned columns = 192;
    CueStrip(const CueTable& table, std::uint64_t start, std::uint64_t samples,
             std::uint64_t frames, unsigned window, unsigned hop, bool spectrogram);
    const std::vector<CueGroup>& groups() const { return groups_; }

private:
    std::vector<CueGroup> groups_;
};

}  // namespace sweepglass
