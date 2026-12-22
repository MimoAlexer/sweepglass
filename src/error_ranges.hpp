#pragma once

#include <cmath>
#include <cstdint>
#include <functional>
#include <limits>
#include <stdexcept>
#include <utility>

namespace sweepglass {

struct ErrorRange {
    std::uint64_t first, last, exceeded, peak_offset;
    double peak;
};

// Only violations are submitted. All offsets are selection-relative, and
// both bounds are inclusive. The sink consumes each completed range in order.
class ErrorRanges {
public:
    ErrorRanges(std::uint64_t gap, std::function<void(const ErrorRange&)> sink)
        : gap_(gap), sink_(std::move(sink)) {
        if (!sink_) throw std::invalid_argument("missing error range sink");
    }

    // d is the rounded magnitude, tail its signed rounding remainder.
    // Compare them separately so exact ties retain the earliest peak.
    void add(std::uint64_t offset, double d, double tail) {
        if (closed_) throw std::logic_error("closed error range stream");
        if (!(d > 0 && d <= 2) || !std::isfinite(tail)) {
            throw std::invalid_argument("invalid error magnitude");
        }
        if (range_.exceeded) {
            if (offset <= range_.last) throw std::invalid_argument("unordered error offsets");
            // Subtraction is safe after the order check, even at UINT64_MAX.
            if (offset - range_.last - 1 > gap_) emit();
        }
        if (!range_.exceeded) {
            range_ = {offset, offset, 1, offset, d};
            peak_tail_ = tail;
            return;
        }
        if (range_.exceeded == std::numeric_limits<std::uint64_t>::max()) {
            throw std::overflow_error("too many errors in one range");
        }
        ++range_.exceeded;
        range_.last = offset;
        if (d > range_.peak || (d == range_.peak && tail > peak_tail_)) {
            range_.peak_offset = offset;
            range_.peak = d;
            peak_tail_ = tail;
        }
    }

    void finish() {
        if (closed_) return;
        if (range_.exceeded) emit();
        closed_ = true;
    }

private:
    void emit() {
        // A throwing sink may have written part of a record. Never retry it.
        closed_ = true;
        sink_(range_);
        range_ = {};
        closed_ = false;
    }

    std::uint64_t gap_;
    std::function<void(const ErrorRange&)> sink_;
    ErrorRange range_{};
    double peak_tail_ = 0;
    bool closed_ = false;
};

}  // namespace sweepglass
