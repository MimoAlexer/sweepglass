#include "axis.hpp"

#include <algorithm>
#include <cmath>
#include <limits>
#include <stdexcept>

namespace sweepglass {

FrequencyAxis::FrequencyAxis(unsigned first, unsigned last, unsigned max_height, bool logarithmic)
    : first_(std::max(first, logarithmic ? 1u : 0u)), last_(last), logarithmic_(logarithmic) {
    if (first_ > last_ || last_ > 32768) throw std::invalid_argument("invalid display frequency range");
    if (logarithmic_) log_span_ = std::log((last_ + 0.5) / (first_ - 0.5));
    rows_.resize(max_height ? std::min(bins(), max_height) : bins(), {last_ + 1, 0});
    for (unsigned k = first_; k <= last_; ++k) {
        // Preserve the linear image's original partition, and make sure every
        // positive center contributes even where log spacing is subpixel.
        const auto r = logarithmic_ ? static_cast<unsigned>(position(k) * height())
                                    : (k - first_) * height() / bins();
        auto& span = rows_[std::min(r, height() - 1)];
        span.first = std::min(span.first, k);
        span.last = k;
    }
    if (logarithmic_) {
        for (unsigned r = 0; r < height(); ++r) {
            // Expanded low bins can leave rows with no center. Sample the
            // nearest bin at the geometric center of each such row.
            if (rows_[r].first <= last_) continue;
            double k = (first_ - 0.5) * std::exp(log_span_ * (r + 0.5) / height());
            // Geometric midpoints such as sqrt(0.5 * 12.5) can land a few
            // ulps below a true half-integer after log/exp. Round ties upward.
            const auto tie = std::floor(k) + 0.5;
            const auto epsilon = 32 * std::numeric_limits<double>::epsilon() * std::max(1.0, k);
            if (std::abs(k - tie) <= epsilon) k = tie;
            const auto nearest = std::clamp(static_cast<unsigned>(std::lround(k)), first_, last_);
            rows_[r] = {nearest, nearest};
        }
    }
}

double FrequencyAxis::position(double bin) const {
    if (bins() == 1) return 0.5;
    if (logarithmic_) return std::log(bin / (first_ - 0.5)) / log_span_;
    return (bin - first_ + 0.5) / bins();
}

std::vector<unsigned> FrequencyAxis::ticks() const {
    if (bins() == 1) return {first_};
    unsigned intervals = std::min(bins() - 1, 8u);
    double octaves = 0;
    if (logarithmic_) {
        octaves = std::log2(static_cast<double>(last_) / first_);
        const auto desired = static_cast<unsigned>(std::ceil(octaves));
        intervals = std::min(intervals, std::max(4u, desired));
    }
    std::vector<unsigned> ticks{first_};
    for (unsigned i = 1; i < intervals; ++i) {
        const auto k = logarithmic_
            ? static_cast<unsigned>(std::lround(first_ * std::exp2(octaves * i / intervals)))
            : first_ + (i * (bins() - 1) + intervals / 2) / intervals;
        const double y = position(k);
        if (y - position(ticks.back()) > 0.065 && position(last_) - y > 0.065) ticks.push_back(k);
    }
    ticks.push_back(last_);
    return ticks;
}

}  // namespace sweepglass
