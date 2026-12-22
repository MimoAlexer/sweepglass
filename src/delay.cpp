#include "delay.hpp"
#include "complex_fft.hpp"
#include "window.hpp"

#include <algorithm>
#include <cmath>
#include <limits>
#include <stdexcept>

namespace sweepglass {

DelayMeter::DelayMeter(unsigned window, unsigned max_lag)
    : window_(window), max_lag_(max_lag) {
    if (!supported_window(window) || !max_lag || max_lag > window / 2) {
        throw std::invalid_argument("invalid delay window or lag limit");
    }
    roots_.resize(covering_transform(window));
    work_.resize(2 * roots_.size());
    complex_fft::prepare_roots(roots_);
}

DelayEstimate DelayMeter::measure(const std::vector<double>& left, const std::vector<double>& right,
                                  std::size_t valid) {
    if (!valid || valid > window_ || valid > left.size() || valid > right.size()) {
        throw std::invalid_argument("invalid delay sample count");
    }
    DelayEstimate out{};
    out.limit = std::min(max_lag_, static_cast<unsigned>(valid / 2));

    // Subtract an observed origin first. Constants become exact zeros and a
    // single PCM32 count of variation on a large DC offset remains visible.
    const long double l0 = left[0], r0 = right[0];
    long double ls = 0, rs = 0;
    for (std::size_t i = 0; i < valid; ++i) {
        if (!std::isfinite(left[i]) || !std::isfinite(right[i])) {
            throw std::invalid_argument("non-finite delay sample");
        }
        ls += left[i] - l0;
        rs += right[i] - r0;
    }
    if (valid < 4) return out;
    const long double lm = ls / valid, rm = rs / valid;
    long double le = 0, re = 0;
    for (std::size_t i = 0; i < valid; ++i) {
        const long double x = (left[i] - l0) - lm;
        const long double y = (right[i] - r0) - rm;
        le += x * x;
        re += y * y;
    }
    if (le == 0 || re == 0) return out;

    // Normalize before multiplication to keep both transforms at unit energy.
    const long double ln = 1 / std::sqrt(le), rn = 1 / std::sqrt(re);
    for (std::size_t i = 0; i < valid; ++i) {
        work_[i] = {static_cast<double>(((left[i] - l0) - lm) * ln),
                    static_cast<double>(((right[i] - r0) - rm) * rn)};
    }
    // Pack the two real signals as Z = L + iR. The extra zeros keep the
    // correlation linear, even when the valid prefix fills the whole window.
    const auto length = work_.size();
    for (std::size_t i = valid; i < length; ++i) work_[i] = 0.0;
    complex_fft::forward(work_, roots_);

    // DC and Nyquist are self-conjugate and occupy bit-reversed slots 0 and 1.
    for (std::size_t i = 0; i < 2; ++i) work_[i] = work_[i].real() * work_[i].imag();

    // In natural order, k and -k have the same trailing zeros and lowest
    // set bit. All higher bits are opposite. After bit reversal the mates
    // therefore mirror each other within each power-of-two range [h, 2h).
    for (std::size_t h = 2; h < length; h *= 2) {
        for (std::size_t i = h, j = 2 * h - 1; i < j; ++i, --j) {
            // 2L[k] = Z[k] + conj(Z[-k]), 2iR[k] = Z[k] - conj(Z[-k]).
            const auto a = work_[i], b = work_[j];
            const double lr = a.real() + b.real(), li = a.imag() - b.imag();
            const double rr = a.imag() + b.imag(), ri = b.real() - a.real();
            work_[i] = {(lr * rr + li * ri) * 0.25, (lr * ri - li * rr) * 0.25};
            work_[j] = std::conj(work_[i]);
        }
    }
    complex_fft::inverse(work_, roots_);

    // IFFT(conj(L) * R)[d] = sum_i left[i] * right[i + d].
    const auto score = [&](int lag) {
        const auto index = lag < 0 ? length - static_cast<std::size_t>(-lag)
                                   : static_cast<std::size_t>(lag);
        return std::clamp(work_[index].real() / static_cast<double>(length), -1.0, 1.0);
    };
    const int limit = static_cast<int>(out.limit);
    const auto strongest = [&] {
        double peak = 0;
        for (int lag = -limit; lag <= limit; ++lag) {
            peak = std::max(peak, std::abs(score(lag)));
        }
        return peak;
    };
    double maximum = strongest();

    // Packing changes the rounding of individual scores by a few ulps.
    // At the tie cutoff even this can reverse a lag or polarity decision.
    // Resolve just those frames with the original separate transforms.
    constexpr double tie = 1e-12;
    constexpr double guard = 64 * std::numeric_limits<double>::epsilon();
    for (int lag = -limit; lag <= limit; ++lag) {
        if (std::abs((maximum - std::abs(score(lag))) - tie) > guard) continue;
        separate_.resize(length);
        for (std::size_t i = 0; i < valid; ++i) {
            work_[i] = static_cast<double>(((left[i] - l0) - lm) * ln);
            separate_[i] = static_cast<double>(((right[i] - r0) - rm) * rn);
        }
        for (std::size_t i = valid; i < length; ++i) work_[i] = separate_[i] = 0.0;
        complex_fft::forward(work_, roots_);
        complex_fft::forward(separate_, roots_);
        for (std::size_t k = 0; k < length; ++k) work_[k] = std::conj(work_[k]) * separate_[k];
        complex_fft::inverse(work_, roots_);
        maximum = strongest();
        break;
    }

    // Compare against the global maximum to avoid chaining near-ties.
    // Ascending order visits the negative lag first at each equal distance.
    double runner_up = 0;
    for (int lag = -limit; lag <= limit; ++lag) {
        const double value = score(lag);
        if (maximum - std::abs(value) <= tie && (!out.lag || std::abs(lag) < std::abs(*out.lag))) {
            runner_up = std::max(runner_up, std::abs(out.correlation.value_or(0.0)));
            out.lag = lag;
            out.correlation = value;
        } else {
            runner_up = std::max(runner_up, std::abs(value));
        }
    }
    out.runner_up = runner_up;
    return out;
}

}  // namespace sweepglass
