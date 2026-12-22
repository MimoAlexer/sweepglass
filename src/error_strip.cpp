#include "error_strip.hpp"

#include <algorithm>
#include <limits>
#include <stdexcept>

namespace sweepglass {

ErrorStrip::ErrorStrip(std::uint64_t samples, std::uint64_t frames, unsigned window,
                       unsigned hop, bool spectrogram) : samples_(samples) {
    if (!samples || samples > std::numeric_limits<std::int64_t>::max() ||
        (spectrogram && !frames)) {
        throw std::invalid_argument("invalid error strip extent");
    }
    const bool centered = spectrogram && frames > 1;
    if (centered && (window < 16 || window > 65536 || window % 2 || !hop || hop > window)) {
        throw std::invalid_argument("invalid error strip window or hop");
    }

    // Work in half samples, preserving odd-hop boundaries. Twice any
    // selection offset fits because real files have signed 64-bit lengths.
    shift_ = centered ? window - hop : 0;
    const auto cells = centered ? frames : samples;
    const auto step = std::uint64_t{2} * (centered ? hop : 1);
    extent_ = static_cast<long double>(cells) * step;
    constexpr auto maximum = std::numeric_limits<std::uint64_t>::max();
    span_ = cells > maximum / step ? maximum : cells * step;

    // The first separating gap is ceil(cells * step / width). Split the
    // product to stay exact even for a plot extending past the selection.
    // Larger-than-uint64 spans or gaps exceed every possible sample offset.
    const auto tail = ((cells % width) * step + width - 1) / width;
    const auto whole = cells / width;
    separation_ = whole > (maximum - tail) / step ? maximum : whole * step + tail;

    // Each separating gap uses at least one unit. Only the two endpoints
    // can contain zero-width groups, so width groups always suffice.
    groups_.reserve(width);
}

void ErrorStrip::add(std::uint64_t first, std::uint64_t end) {
    if (first >= end || end > samples_ || (!groups_.empty() && first < groups_.back().end)) {
        throw std::invalid_argument("expected ordered disjoint error intervals inside selection");
    }
    const auto position = [this](std::uint64_t sample) {
        return sample * 2 > shift_ ? sample * 2 - shift_ : 0;
    };
    const auto left = std::min(position(first), span_);
    const auto raw_end = position(end);
    const auto right = std::min(raw_end, span_);
    const bool before = first * 2 < shift_;
    const bool after = raw_end > span_;
    // One or more real samples per interval bounds IDs by samples_.
    const auto id = groups_.empty() ? 1 : groups_.back().last_id + 1;
    const auto x_end = static_cast<double>(right / extent_);
    if (!groups_.empty() && left - previous_right_ < separation_) {
        auto& group = groups_.back();
        group.last_id = id;
        group.end = end;
        group.right = x_end;
        group.before |= before;
        group.after |= after;
    } else {
        groups_.push_back({id, id, first, end, static_cast<double>(left / extent_), x_end,
                           before, after});
    }
    previous_right_ = right;
}

}  // namespace sweepglass
