#pragma once

#include "cue_table.hpp"

#include <cstdint>
#include <vector>

namespace sweepglass {

// Capture detections in the closed output interval, preserving the original
// IDs and rebasing both PCM offsets to the first sample of the copied audio.
class DetectedCues {
public:
    DetectedCues(std::uint64_t start, std::uint64_t samples);
    // Only retained points must have increasing IDs and nondecreasing samples.
    void add(std::uint64_t id, std::uint64_t sample);
    const std::vector<Cue>& points() const { return points_; }

private:
    std::uint64_t start_, end_;
    std::vector<Cue> points_;
};

}  // namespace sweepglass
