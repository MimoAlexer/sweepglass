#pragma once

#include "triad.hpp"

#include <cstdint>
#include <optional>

namespace sweepglass {

struct TriadSpan {
    unsigned root;
    bool minor;
    std::uint64_t first_frame, last_frame, detected_frames;
    double mean_coverage, mean_margin, mean_weakest;
};

// Call once per frame, starting at zero. Rejected frames may link equal
// detections, but only detections contribute to endpoints, counts and means.
class TriadSequence {
public:
    TriadSequence(unsigned gap, unsigned minimum);
    std::optional<TriadSpan> update(const TriadResult& observation);
    std::optional<TriadSpan> finish();

private:
    struct Sum {
        long double total = 0, correction = 0;
        void add(double x);
    };
    std::optional<TriadSpan> close();

    unsigned gap_, minimum_;
    std::uint64_t next_frame_ = 0;
    TriadSpan current_{};
    Sum coverage_, margin_, weakest_;
    bool finished_ = false;
};

}  // namespace sweepglass
