#include "peak_filter.hpp"
#include "window.hpp"

#include <algorithm>
#include <cmath>
#include <limits>
#include <stdexcept>

namespace sweepglass {

PeakFilter::PeakFilter(unsigned fft, unsigned rate, std::optional<double> minimum_db,
                       double spacing_hz)
    : count_(fft / 2 + 1), distance_(0), minimum_db_(minimum_db) {
    if (!supported_length(fft) || !rate || !(spacing_hz >= 0 && spacing_hz <= rate / 2.0) ||
        (minimum_db && !(*minimum_db >= 0 && *minimum_db <= 240))) {
        throw std::invalid_argument("invalid peak filter grid, prominence or spacing");
    }
    // First allowed bin distance. delta * rate fits in 47 bits, and dividing
    // by a power of two is exact. Avoid rounding spacing_hz * fft / rate up.
    std::size_t high = fft / 2;
    while (distance_ < high) {
        const auto delta = (distance_ + high) / 2;
        if (static_cast<double>(delta) * rate / fft < spacing_hz) distance_ = delta + 1;
        else high = delta;
    }
    if (distance_ > 1) blocked_.resize(count_);
    heights_.reserve(count_);
}

void PeakFilter::find_bases() const {
    bases_.resize(count_);
    stack_.reserve(count_);
    // Each entry summarizes a contiguous interval ending at a decreasing
    // stack height. Pop all lower or equal heights, accumulating their minima
    // until the nearest strictly higher sample. Each entry is popped at most once.
    const auto side = [&](double height) {
        double minimum = height;
        while (!stack_.empty() && stack_.back().height <= height) {
            minimum = std::min(minimum, stack_.back().minimum);
            stack_.pop_back();
        }
        stack_.push_back({height, minimum});
        return minimum;
    };
    stack_.clear();
    for (std::size_t k = 0; k < count_; ++k) bases_[k] = side(heights_[k]);
    stack_.clear();
    for (std::size_t k = count_; k-- > 0;) {
        const double right = side(heights_[k]);
        if (k == 0) bases_[k] = right;
        else if (k + 1 < count_) bases_[k] = std::max(bases_[k], right);
    }
    ready_ = true;
}

double PeakFilter::prominence_db(std::size_t bin) const {
    if (bin >= count_) throw std::out_of_range("peak prominence bin outside spectrum");
    if (heights_.empty()) throw std::logic_error("no spectrum supplied for prominence");
    if (!ready_) find_bases();
    const double peak = heights_[bin], base = bases_[bin];
    if (peak == 0) return 0;
    if (base == 0) return std::numeric_limits<double>::infinity();
    const double ratio = peak / base;
    if (std::isfinite(ratio)) return 20 * std::log10(ratio);
    // An extremely small nonzero floor still gives a finite prominence.
    return 20 * (std::log10(peak) - std::log10(base));
}

std::vector<Peak> PeakFilter::apply(const std::vector<double>& amplitudes,
                                    const std::vector<Peak>& ranked, std::size_t limit) {
    if (amplitudes.size() != count_) throw std::invalid_argument("wrong peak spectrum length");
    for (double a : amplitudes) {
        if (!std::isfinite(a) || a < 0) throw std::invalid_argument("invalid peak spectrum");
    }
    for (const auto& peak : ranked) {
        if (peak.bin >= count_ || !(peak.amplitude > 0) || !std::isfinite(peak.amplitude)) {
            throw std::invalid_argument("invalid ranked peak");
        }
    }
    heights_ = amplitudes;
    ready_ = false;
    // Preserve interior plateaus and the reported raw Peak. Only the two
    // spectral endpoints may snap to a nearly equal Hann neighbor.
    const auto snap = [&](std::size_t edge, std::size_t neighbor) {
        const double x = heights_[edge], y = heights_[neighbor];
        constexpr double tolerance = 64 * std::numeric_limits<double>::epsilon();
        if (std::abs(x - y) <= tolerance * std::max(x, y)) heights_[edge] = y;
    };
    snap(0, 1);
    snap(count_ - 1, count_ - 2);

    std::vector<Peak> result;
    result.reserve(std::min(limit, ranked.size()));
    std::fill(blocked_.begin(), blocked_.end(), 0);
    for (const auto& peak : ranked) {
        if (result.size() == limit) break;
        const auto k = peak.bin;
        if (!blocked_.empty() && blocked_[k]) continue;
        if (minimum_db_ && prominence_db(k) < *minimum_db_) continue;
        result.push_back(peak);
        if (!blocked_.empty()) {
            // Accepted centers are at least distance_ apart, so at most two
            // exclusion intervals cover any one bin across the whole sweep.
            const auto first = k < distance_ ? 0 : k - distance_ + 1;
            const auto end = std::min(count_, k + distance_);
            std::fill(blocked_.data() + first, blocked_.data() + end, 1);
        }
    }
    return result;
}

}  // namespace sweepglass
