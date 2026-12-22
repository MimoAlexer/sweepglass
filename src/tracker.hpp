#pragma once

#include <array>
#include <cstdint>
#include <vector>

namespace sweepglass {

struct Detection {
    double bin;        // Integer or refined, in [0,32768].
    double amplitude;  // Positive linear amplitude.
};

struct Association {
    std::uint64_t id;     // Never reused during this tracker's lifetime.
    std::uint64_t point;  // One-based count of matched observations.
    unsigned gap;         // Missing frames before this observation.
};

// Call once per consecutive frame, including frames with no detections.
// Accepts up to 32 detections per frame, max_step_bins in [0.01,32768],
// and max_gap in [0,12]. Returns one association per input, in input order.
// No lookahead. Unresolved coincident tones can be inherently ambiguous.
class Tracker {
public:
    Tracker(double max_step_bins, unsigned max_gap);
    std::vector<Association> update(const std::vector<Detection>& detections);

private:
    struct Observation {
        double bin;
        unsigned age;  // Frames before the most recent hit.
    };

    struct Track {
        std::uint64_t id = 0;
        std::uint64_t point = 0;
        unsigned gap = 0;
        double log_level = 0.0;
        double velocity = 0.0;
        double intercept_shift = 0.0;
        std::array<Observation, 16> history{};  // Most recent hit first.

        void append(double bin, double level);
        double cost(double bin, double level, double max_step) const;
    };

    double max_step_;
    unsigned max_gap_;
    std::uint64_t last_id_ = 0;
    std::vector<Track> tracks_;  // Kept in ascending ID order.
};

}  // namespace sweepglass
