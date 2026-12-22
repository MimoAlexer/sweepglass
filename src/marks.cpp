#include "marks.hpp"

#include <stdexcept>

namespace sweepglass {

EventStrip::EventStrip(std::uint64_t extent) : extent_(extent) {
    if (!extent_) throw std::invalid_argument("event strip needs a positive extent");
    // gap * width < extent, without forming the possibly overflowing product.
    max_gap_ = (extent_ - 1) / width;
    // Each separating gap spans at least one display unit. With nonempty
    // events there can be at most width - 1 such gaps.
    groups_.reserve(width);
}

void EventStrip::add(std::uint64_t start, std::uint64_t end) {
    if (start >= end || end > extent_ || (!groups_.empty() && start < groups_.back().end)) {
        throw std::invalid_argument("event strip expects ordered disjoint intervals within extent");
    }
    if (groups_.empty()) {
        groups_.push_back({1, 1, start, end});
        return;
    }
    auto& last = groups_.back();
    // Each accepted interval consumes at least one integer unit. Therefore
    // last.last_id <= last.end <= start < end, so its successor always fits.
    const auto id = last.last_id + 1;
    if (start - last.end <= max_gap_) {
        last.last_id = id;
        last.end = end;
    } else {
        groups_.push_back({id, id, start, end});
    }
}

}  // namespace sweepglass
