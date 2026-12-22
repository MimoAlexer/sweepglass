#pragma once

#include "flux.hpp"

#include <cstdint>
#include <vector>

namespace sweepglass {

struct OnsetMark {
    std::uint64_t first_id, last_id;  // Inclusive, one-based onset IDs.
    std::uint64_t first, last, peak;   // Inclusive positions, earliest strongest rise.
    Flux flux;
};

// One mark per occupied display column. Positions must arrive in increasing
// order. The optional half-step applies only to column assignment.
class OnsetStrip {
public:
    static constexpr unsigned columns = 192;
    OnsetStrip(std::uint64_t extent, bool centers);
    void add(std::uint64_t position, const Flux& flux);
    const std::vector<OnsetMark>& groups() const { return groups_; }

private:
    std::uint64_t extent_;
    bool centers_;
    unsigned last_column_ = columns;
    std::vector<OnsetMark> groups_;
};

}  // namespace sweepglass
