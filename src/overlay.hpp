#pragma once

#include "tracker.hpp"

#include <array>
#include <cstdint>
#include <map>
#include <vector>

namespace sweepglass {

struct TracePoint {
    std::uint64_t frame;
    double bin;      // Absolute, possibly refined bin number.
    bool move;       // Starts a new run. Never connect across an observation gap.
};

struct Trace {
    std::uint64_t id = 0, hits = 0;
    double score = 0;
    std::vector<TracePoint> points;
};

// A streaming summary of the same associations written to the track table.
// No history is needed for discarded tracks or for hidden portions of a run.
class TrackOverlay {
public:
    static constexpr unsigned columns = 1152;
    static constexpr unsigned max_traces = 6;
    static constexpr unsigned min_hits = 3;
    TrackOverlay(unsigned limit, unsigned max_gap, std::uint64_t frames,
                 unsigned first_display_bin, unsigned last_display_bin);
    void update(std::uint64_t frame, const std::vector<Detection>& detections,
                const std::vector<Association>& links);
    std::vector<Trace> finish();
private:
    struct Sample {
        std::uint64_t frame, run;
        double bin;
    };
    struct Candidate {
        Trace trace;
        std::uint64_t last_seen = 0, last_visible = 0, run = 0, saved_run = 0;
        unsigned column = columns;
        std::array<Sample, 4> bucket{};  // first, minimum, maximum, last
        void add(std::uint64_t frame, unsigned gap, const Detection& detection, unsigned x);
        void flush();
    };
    void finalize(Candidate& candidate);
    unsigned limit_, max_gap_;
    std::uint64_t frames_, next_ = 0;
    double lower_, upper_;
    std::map<std::uint64_t, Candidate> live_;
    std::vector<Trace> leaders_;
};

}  // namespace sweepglass
