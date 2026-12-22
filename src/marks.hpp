#pragma once

#include <cstdint>
#include <vector>

namespace sweepglass {

struct Mark {
    std::uint64_t first_id, last_id;  // Inclusive one-based input IDs.
    std::uint64_t start, end;         // Half-open outer interval.
};

// Feed disjoint events in time order. Only the display groups coalesce,
// and only across gaps strictly narrower than one SVG unit.
class EventStrip {
public:
    static constexpr unsigned width = 1152;
    explicit EventStrip(std::uint64_t extent);
    void add(std::uint64_t start, std::uint64_t end);
    const std::vector<Mark>& groups() const { return groups_; }

private:
    std::uint64_t extent_, max_gap_;
    std::vector<Mark> groups_;
};

}  // namespace sweepglass
