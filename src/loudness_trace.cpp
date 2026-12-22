#include "loudness_trace.hpp"

#include <algorithm>
#include <cmath>
#include <cstddef>
#include <stdexcept>

namespace sweepglass {

LoudnessTrace::LoudnessTrace(std::uint64_t history_rows, unsigned columns)
    : rows_(history_rows), width_(std::min<std::uint64_t>(history_rows, columns)) {
    if (rows_ > LoudnessMeter::max_blocks + 3 || !columns || columns > 16384) {
        throw std::invalid_argument("invalid loudness trace dimensions");
    }
    const auto capacity = static_cast<std::size_t>(std::min(rows_, 4 * width_));
    momentary_.points.reserve(capacity);
    short_term_.points.reserve(capacity);
}

void LoudnessTrace::Series::add(const LoudnessTick& row, std::optional<double> level) {
    // Count runs before decimating. A gap may lie entirely inside one column.
    if (!level) {
        present = false;
        return;
    }
    if (!present) ++run;
    present = true;
    last = {row.tick, row.end, run, *level};
    if (!first.tick) {
        first = minimum = maximum = last;
    } else {
        if (*level < minimum.lufs) minimum = last;
        if (*level > maximum.lufs) maximum = last;
    }
}

void LoudnessTrace::Series::flush() {
    if (!first.tick) return;
    // Extrema are bracketed by first and last. Emit in time order and
    // suppress every duplicate tick without copying the whole column.
    if (maximum.tick < minimum.tick) std::swap(minimum, maximum);
    points.push_back(first);
    if (points.back().tick != minimum.tick) points.push_back(minimum);
    if (points.back().tick != maximum.tick) points.push_back(maximum);
    if (points.back().tick != last.tick) points.push_back(last);
    first.tick = 0;
}

void LoudnessTrace::add(const LoudnessTick& row) {
    if (seen_ == rows_) throw std::logic_error("too many loudness trace ticks");
    if (row.tick != seen_ + 1 || (row.momentary_lufs && !std::isfinite(*row.momentary_lufs)) ||
        (row.short_term_lufs && !std::isfinite(*row.short_term_lufs))) {
        throw std::invalid_argument("invalid loudness trace tick");
    }
    // Both dimensions are bounded. This product is less than 2^38.
    const auto column = seen_ * width_ / rows_;
    if (column != column_) {
        momentary_.flush();
        short_term_.flush();
        column_ = column;
    }
    momentary_.add(row, row.momentary_lufs);
    short_term_.add(row, row.short_term_lufs);
    if (++seen_ == rows_) {
        momentary_.flush();
        short_term_.flush();
    }
}

std::vector<LoudnessPoint> LoudnessTrace::momentary() const {
    if (seen_ != rows_) throw std::logic_error("incomplete loudness trace");
    return momentary_.points;
}

std::vector<LoudnessPoint> LoudnessTrace::short_term() const {
    if (seen_ != rows_) throw std::logic_error("incomplete loudness trace");
    return short_term_.points;
}

}  // namespace sweepglass
