#pragma once

#include "axis.hpp"
#include "geometry.hpp"
#include "window.hpp"

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <optional>
#include <stdexcept>
#include <vector>

namespace sweepglass {

// Map reassigned coordinates to the original analysis grid before pooling
// into pixels. Rows are inclusive spans counted upward from the bottom.
class ReassignedGrid {
public:
    ReassignedGrid(const FrequencyAxis& axis, std::uint64_t frames, unsigned width,
                   unsigned fft, unsigned window, unsigned hop, unsigned rate)
        : frames_(frames), width_(width), fft_(fft), window_(window), hop_(hop),
          rate_(rate), first_(axis.first()) {
        if (!frames || !width || width > 1048576 || !supported_length(fft) ||
            !supported_window(window) || window > fft || !hop || hop > window ||
            !rate || first_ + axis.bins() - 1 > fft / 2) {
            throw std::invalid_argument("invalid reassigned display grid");
        }
        // A single row can pool several bins, and expanded logarithmic bins
        // can cover several rows. Preserve both cases with one inverse map.
        rows_.resize(axis.bins(), {axis.height(), 0});
        for (unsigned r = 0; r < axis.height(); ++r) {
            const auto span = axis.row(r);
            for (unsigned k = span.first; k <= span.last; ++k) {
                auto& dest = rows_[k - first_];
                dest.first = std::min(dest.first, r);
                dest.last = r;
            }
        }
    }

    unsigned column(std::uint64_t index, double sample_offset) const {
        if (index >= frames_ || !std::isfinite(sample_offset)) {
            throw std::invalid_argument("invalid reassigned frame position");
        }
        // Round a relative displacement only. Converting a large absolute
        // frame index to floating point can erase a one-frame move.
        const auto delta = nearest((static_cast<long double>(sample_offset) - window_ / 2) / hop_);
        const auto room = delta < 0 ? index : frames_ - 1 - index;
        const auto distance = std::abs(delta);
        const auto step = distance >= 0x1p64L ? room
                       : std::min(room, static_cast<std::uint64_t>(distance));
        return plot_column(delta < 0 ? index - step : index + step, width_, frames_, false);
    }

    std::optional<BinSpan> rows(double frequency_hz) const {
        // Reject unbounded estimates before multiplication. A frequency
        // just outside a bin center can still round into the selection.
        if (!std::isfinite(frequency_hz) || std::abs(frequency_hz) > rate_) return std::nullopt;
        const auto bin = nearest(static_cast<long double>(frequency_hz) * fft_ / rate_);
        if (bin < first_ || bin >= first_ + rows_.size()) return std::nullopt;
        return rows_[static_cast<unsigned>(bin) - first_];
    }

private:
    static long double nearest(long double value) {
        const auto lower = std::floor(value);
        // Snap half ties toward the higher index, including negative shifts.
        return value - lower >= .5L - 1e-8L ? lower + 1 : lower;
    }

    std::uint64_t frames_;
    unsigned width_, fft_, window_, hop_, rate_, first_;
    std::vector<BinSpan> rows_;
};

}  // namespace sweepglass
