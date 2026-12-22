#include "true_peak.hpp"

#include <cmath>
#include <limits>
#include <stdexcept>

namespace sweepglass {
namespace {

struct Pair {
    double even, odd, middle;
};

std::array<Pair, 16> kernel() {
    // Taps run from k = -15 through 16. At q = 3/4 the taps reverse
    // those at q = 1/4, and the half-sample kernel is symmetric.
    const long double pi = std::acos(-1.0L);
    const auto tap = [pi](long double d) {
        const auto x = pi * d;
        const auto blackman = .42L + .5L * std::cos(x / 16) + .08L * std::cos(x / 8);
        return blackman * std::sin(x) / x;
    };
    std::array<long double, 16> left{}, right{}, middle{};
    long double quarter_sum = 0, middle_sum = 0;
    for (std::size_t i = 0; i < left.size(); ++i) {
        left[i] = tap(i - 15.25L);
        right[i] = tap(15.75L - i);
        middle[i] = tap(i - 15.5L);
        quarter_sum += left[i] + right[i];
        middle_sum += 2 * middle[i];
    }
    std::array<Pair, 16> pairs{};
    for (std::size_t i = 0; i < pairs.size(); ++i) {
        pairs[i] = {static_cast<double>((left[i] + right[i]) / (2 * quarter_sum)),
                    static_cast<double>((left[i] - right[i]) / (2 * quarter_sum)),
                    static_cast<double>(middle[i] / middle_sum)};
    }
    return pairs;
}

}  // namespace

void TruePeakMeter::add(double input) {
    if (finished_) throw std::logic_error("true peak meter already finalized");
    if (!std::isfinite(input)) throw std::invalid_argument("non-finite true peak sample");
    if (stats_.samples == std::numeric_limits<std::uint64_t>::max()) {
        throw std::overflow_error("true peak sample count overflow");
    }
    if (!stats_.samples) ring_.fill(input);  // Hold the first sample at the left edge.
    const double magnitude = std::abs(input);
    if (magnitude > stats_.sample_peak) {
        stats_.sample_peak = magnitude;
        stats_.sample_peak_index = stats_.samples;
    }
    ++stats_.samples;
    append(input);
}

void TruePeakMeter::consider(double value, unsigned quarter) {
    const double magnitude = std::abs(value);
    if (magnitude > stats_.true_peak) {
        stats_.true_peak = magnitude;
        stats_.true_peak_index = interval_;
        stats_.quarter = quarter;
    }
}

void TruePeakMeter::append(double input) {
    ring_[head_] = ring_[head_ + 32] = input;
    head_ = (head_ + 1) % 32;
    if (warmup_) {
        --warmup_;
        return;
    }

    static const auto pairs = kernel();
    const auto* x = ring_.data() + head_;
    // Evaluate deviations from a symmetric baseline. All deviations
    // vanish on a constant selection, even with rounded coefficients.
    const double base = (x[15] + x[16]) * .5;
    double even = 0, odd = 0, middle = 0;
    for (std::size_t i = 0; i < pairs.size(); ++i) {
        const double left = x[i] - base, right = x[31 - i] - base;
        const double sum = left + right;
        even += pairs[i].even * sum;
        odd += pairs[i].odd * (left - right);
        middle += pairs[i].middle * sum;
    }

    consider(x[15], 0);
    consider(base + even + odd, 1);
    consider(base + middle, 2);
    consider(base + even - odd, 3);
    ++interval_;
}

TruePeakStats TruePeakMeter::finalize() {
    if (finished_ || !stats_.samples) throw std::logic_error("invalid true peak finalization");
    // The final interval ends at the last real sample, so only 15 held
    // samples are needed for its 16-sample lookahead, even on short clips.
    const double last = ring_[head_ + 31];
    for (unsigned i = 0; i < 15; ++i) append(last);
    consider(last, 0);
    finished_ = true;
    return stats_;
}

}  // namespace sweepglass
