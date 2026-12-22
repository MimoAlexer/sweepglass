#include "reassign.hpp"
#include "complex_fft.hpp"
#include "window.hpp"

#include <algorithm>
#include <cmath>
#include <stdexcept>

namespace sweepglass {

Reassignment::Reassignment(unsigned fft, unsigned window, unsigned rate)
    : fft_(fft), window_(window), rate_(rate) {
    if (!supported_length(fft) || !supported_window(window) || window > fft || !rate) {
        throw std::invalid_argument("invalid reassignment FFT, Hann window or rate");
    }
    work_.resize(fft);
    result_.resize(fft / 2 + 1);
    roots_.resize(fft / 2);
    complex_fft::prepare_roots(roots_);
    // The DIF transform leaves both members of each pair bit reversed.
    reversed_.resize(fft);
    for (unsigned k = 1; k < fft; ++k) {
        reversed_[k] = static_cast<std::uint16_t>(reversed_[k / 2] / 2 + (k % 2) * (fft / 2));
    }

    // Pack T/M and MD/(8*pi) = sin(2*pi*n/M)/8 at similar magnitudes.
    // Generate the Hann exactly as in Spectrum, including the second half.
    weights_.resize(window);
    for (unsigned i = 0; i < window / 2; ++i) {
        const auto root = fft % window == 0 ? roots_[i * (fft / window)]
            : std::polar(1.0, -2.0 * std::acos(-1.0) * i / window);
        const double t = static_cast<double>(i) / window;
        const double d = -root.imag() / 8;
        weights_[i] = {(t - .5) * ((1 - root.real()) / 2), d};
        weights_[i + window / 2] = {t * ((1 + root.real()) / 2), -d};
    }
}

const std::vector<Reassigned>& Reassignment::estimate(
    const std::vector<double>& input, const std::vector<std::complex<double>>& coefficients) {
    if (input.size() != window_ || coefficients.size() != result_.size()) {
        throw std::invalid_argument("wrong sample or coefficient count for reassignment");
    }
    for (unsigned i = 0; i < window_; ++i) {
        if (!std::isfinite(input[i])) throw std::invalid_argument("non-finite reassignment sample");
        work_[i] = weights_[i] * input[i];
    }
    for (const auto& c : coefficients) {
        if (!std::isfinite(c.real()) || !std::isfinite(c.imag())) {
            throw std::invalid_argument("non-finite reassignment coefficient");
        }
    }
    std::fill(work_.begin() + window_, work_.end(), 0.0);
    complex_fft::forward(work_, roots_);

    const double scale = 4.0 / window_ / window_;
    for (unsigned k = 0; k <= fft_ / 2; ++k) {
        auto& point = result_[k];
        point = {};
        const auto c = coefficients[k];
        const double magnitude = std::max(std::abs(c.real()), std::abs(c.imag()));
        if (magnitude == 0) continue;

        // For the packed transform Z, a+b = 2*Xt/M and a-b = i*M*Xd/(4*pi).
        // Thus Re((a-b)/C) supplies the negative imaginary derivative ratio.
        // C = g*X/M, with g = 2 at DC/Nyquist and 4 at interior bins.
        const auto a = work_[reversed_[k]];
        const auto b = std::conj(work_[reversed_[k ? fft_ - k : 0]]);
        // Scale the divisor before projecting. Squaring a tiny nonzero
        // coefficient directly can underflow and erase an otherwise valid fit.
        const auto direction = c / magnitude;
        const double weight = (k == 0 || k == fft_ / 2 ? 1.0 : 2.0) / std::norm(direction);
        const auto project = [&](std::complex<double> x) {
            return (x.real() * direction.real() + x.imag() * direction.imag()) * weight;
        };
        const double offset = window_ / 2.0 + project(a + b) / magnitude;
        const double hz = rate_ * (static_cast<double>(k) / fft_ + scale * project(a - b) / magnitude);
        if (std::isfinite(offset) && std::isfinite(hz)) point = {offset, hz, true};
    }
    return result_;
}

}  // namespace sweepglass
