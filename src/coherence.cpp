#include "coherence.hpp"
#include "window.hpp"

#include <algorithm>
#include <cmath>
#include <limits>
#include <stdexcept>

namespace sweepglass {
namespace {

constexpr long double tolerance = 256.0L * std::numeric_limits<double>::epsilon();

long double maximum_power(const std::vector<std::complex<double>>& spectrum) {
    long double maximum = 0;
    for (const auto& z : spectrum) {
        const long double x = z.real(), y = z.imag();
        const long double power = x * x + y * y;
        if (!std::isfinite(power)) throw std::invalid_argument("non-finite coherence spectrum");
        maximum = std::max(maximum, power);
    }
    return maximum;
}

}  // namespace

Coherence::Coherence(unsigned fft, unsigned rate, unsigned first, unsigned last, unsigned window)
    : half_(fft / 2), first_(first), last_(last), padding_(padding_factor(fft, window)) {
    if (!rate || first > last || last > half_) {
        throw std::invalid_argument("invalid coherence FFT size, rate or bin range");
    }
    bin_hz_ = static_cast<double>(rate) / fft;
    bins_.resize(last - first + 1);
}

void Coherence::Sum::add(long double x) {
    // Neumaier summation preserves weak residuals between opposing phases.
    const long double next = total + x;
    correction += std::abs(total) >= std::abs(x) ? (total - next) + x : (x - next) + total;
    total = next;
}

void Coherence::update(const std::vector<std::complex<double>>& left,
                       const std::vector<std::complex<double>>& right) {
    if (left.size() != half_ + 1 || right.size() != half_ + 1) {
        throw std::invalid_argument("wrong spectrum length for coherence");
    }
    if (frames_ == std::numeric_limits<std::uint64_t>::max()) {
        throw std::overflow_error("coherence frame counter exhausted");
    }
    // Validate both channels before updating. A crop must never lower the
    // numerical resolution floor by hiding a strong bin elsewhere.
    const auto left_max = maximum_power(left);
    const auto right_max = maximum_power(right);
    left_reference_.add(left_max);
    right_reference_.add(right_max);
    for (unsigned k = first_; k <= last_; ++k) {
        auto& bin = bins_[k - first_];
        const long double a = left[k].real(), b = left[k].imag();
        const long double c = right[k].real(), d = right[k].imag();
        bin.left.add(a * a + b * b);
        bin.right.add(c * c + d * d);
        // conj(left) * right gives negative phase for a delayed right channel.
        bin.real.add(a * c + b * d);
        bin.imag.add(a * d - b * c);
    }
    ++frames_;
}

CoherenceBin Coherence::at(unsigned k) const {
    if (k < first_ || k > last_) throw std::out_of_range("bin outside coherence selection");
    if (!frames_) throw std::logic_error("no spectra supplied for coherence");
    const auto& bin = bins_[k - first_];
    const auto l = bin.left.value(), r = bin.right.value();
    const auto re = bin.real.value(), im = bin.imag.value();
    const auto scale = (k == 0 || k == half_ ? 2.0L : 1.0L) / (3.0L * frames_ * bin_hz_ * padding_);
    CoherenceBin out{static_cast<double>(l * scale), static_cast<double>(r * scale),
                     static_cast<double>(re * scale), static_cast<double>(im * scale),
                     std::nullopt, std::nullopt};

    // Common density factors cancel in the ratios. Work with sums directly
    // so that a quiet channel's PSD need not be multiplied by another small PSD.
    constexpr auto floor = tolerance * tolerance;
    if (l <= floor * left_reference_.value() || r <= floor * right_reference_.value()) {
        return out;
    }
    const long double magnitude = std::hypot(re, im);
    const long double joint = std::sqrt(l) * std::sqrt(r);
    if (frames_ >= 2) {
        const long double ratio = magnitude / joint;
        out.coherence = static_cast<double>(std::clamp(ratio * ratio, 0.0L, 1.0L));
    }
    if (magnitude > tolerance * joint) {
        if (std::abs(im) <= tolerance * magnitude) {
            out.phase_deg = re < 0 ? 180.0 : 0.0;
        } else {
            out.phase_deg = static_cast<double>(std::atan2(im, re) * 180.0L / std::acos(-1.0L));
        }
    }
    return out;
}

}  // namespace sweepglass
