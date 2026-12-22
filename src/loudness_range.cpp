#include "loudness_range.hpp"

#include <algorithm>
#include <cmath>
#include <cstddef>
#include <stdexcept>

namespace sweepglass {
namespace {

// Interpolate in LUFS. Take the quotient and remainder before converting
// to floating point so exact percentile ranks always select one reading.
double percentile(const double* sorted, std::size_t count, unsigned percent) {
    const auto rank = (count - 1) * percent;
    const auto index = rank / 100;
    const auto remainder = rank % 100;
    if (!remainder) return sorted[index];
    const long double a = sorted[index], b = sorted[index + 1];
    return static_cast<double>(a + (b - a) * remainder / 100);
}

}  // namespace

LoudnessRange::LoudnessRange(std::uint64_t expected_windows) : expected_(expected_windows) {
    if (expected_ > max_windows) throw std::length_error("too many loudness range windows");
    levels_.reserve(static_cast<std::size_t>(expected_));
}

void LoudnessRange::add(std::optional<double> short_term_lufs) {
    if (finished_ || seen_ == expected_) throw std::logic_error("unexpected loudness range window");
    if (short_term_lufs) {
        if (!std::isfinite(*short_term_lufs)) throw std::invalid_argument("non-finite short-term loudness");
        if (*short_term_lufs >= absolute_gate_lufs) levels_.push_back(*short_term_lufs);
    }
    ++seen_;
}

LoudnessRangeStats LoudnessRange::finalize() {
    if (finished_) throw std::logic_error("loudness range already finalized");
    if (seen_ != expected_) throw std::logic_error("incomplete loudness range analysis");
    finished_ = true;
    LoudnessRangeStats result;
    result.windows = seen_;
    result.absolute_windows = levels_.size();
    if (levels_.empty()) return result;

    // Express power relative to the loudest window. Both the LUFS offset
    // and the common reference cancel. Sum from quietest to loudest.
    std::sort(levels_.begin(), levels_.end());
    const long double peak = levels_.back();
    long double total = 0, correction = 0;
    for (double lufs : levels_) {
        const auto power = std::pow(10.0L, (lufs - peak) / 10);
        const auto adjusted = power - correction;
        const auto next = total + adjusted;
        correction = (next - total) - adjusted;
        total = next;
    }
    result.relative_gate_lufs = static_cast<double>(peak + 10 * std::log10(total / levels_.size()) - 20);
    result.effective_gate_lufs = std::max(absolute_gate_lufs, *result.relative_gate_lufs);

    // The maximum always survives. The gated readings form a contiguous
    // suffix, so both percentiles use the original storage.
    const auto first = std::lower_bound(levels_.begin(), levels_.end(), *result.effective_gate_lufs);
    const auto count = static_cast<std::size_t>(levels_.end() - first);
    result.gated_windows = count;
    result.low_lufs = percentile(&*first, count, 10);
    result.high_lufs = percentile(&*first, count, 95);
    result.range_lu = *result.high_lufs - *result.low_lufs;
    return result;
}

}  // namespace sweepglass
