#include "noise_profile.hpp"
#include "window.hpp"

#include <algorithm>
#include <cmath>
#include <limits>
#include <stdexcept>

namespace sweepglass {

NoiseProfile::NoiseProfile(unsigned fft, unsigned window)
    : half_(fft / 2), scale_(window / 4.0) {
    if (!supported_length(fft) || !supported_window(window) || window > fft) {
        throw std::invalid_argument("invalid noise profile FFT or Hann window length");
    }
    bins_.resize(half_ + 1);
}

void NoiseProfile::observe(const std::vector<double>& amplitudes) {
    if (amplitudes.size() != bins_.size()) {
        throw std::invalid_argument("wrong spectrum length for noise profile");
    }
    if (frames_ == std::numeric_limits<std::uint64_t>::max()) {
        throw std::overflow_error("noise profile frame counter exhausted");
    }
    // Reject an invalid frame before mutating any bin. The raw squared
    // magnitude must also be representable in the output vector.
    const double limit = std::sqrt(std::numeric_limits<double>::max()) / scale_;
    for (unsigned k = 0; k <= half_; ++k) {
        const double bound = (k == 0 || k == half_) ? limit / 2 : limit;
        if (!(amplitudes[k] >= 0 && amplitudes[k] <= bound)) {
            throw std::invalid_argument("invalid noise profile amplitude");
        }
    }
    for (unsigned k = 0; k <= half_; ++k) {
        // Spectrum divides by M/2 and doubles only interior amplitudes.
        // Zero padding changes the frequency grid, never this scale.
        const long double scale = (k == 0 || k == half_) ? 2 * scale_ : scale_;
        const long double raw = amplitudes[k] * scale;
        auto& bin = bins_[k];
        const long double adjusted = raw * raw - bin.correction;
        const long double total = bin.sum + adjusted;
        bin.correction = (total - bin.sum) - adjusted;
        bin.sum = total;
    }
    ++frames_;
}

std::vector<double> NoiseProfile::raw_power() const {
    if (!frames_) throw std::logic_error("noise profile requires at least one frame");
    std::vector<double> result(bins_.size());
    for (unsigned k = 0; k <= half_; ++k) {
        result[k] = static_cast<double>(bins_[k].sum / frames_);
    }
    return result;
}

double noise_gain(double power, double noise, double factor, double minimum) {
    if (!std::isfinite(power) || !std::isfinite(noise) || power < 0 || noise < 0 ||
        !(factor >= 0 && factor <= 100 && minimum >= 0 && minimum <= 1)) {
        throw std::invalid_argument("invalid spectral subtraction parameters");
    }
    if (noise == 0 || factor == 0 || minimum == 1) return 1;
    if (power == 0) return minimum;

    // Leave headroom for a factor up to 100 and for near cancellation of a
    // product of two significands. Rescale only at extreme binary64 exponents.
    using Real = std::numeric_limits<double>;
    if (noise > Real::max() / 128 || power < Real::min() / Real::epsilon() / Real::epsilon()) {
        int p, n, f;
        power = std::frexp(power, &p);
        noise = std::frexp(noise, &n);
        factor = std::frexp(factor, &f);
        const int shift = n + f - p;
        // Each mantissa lies in [0.5, 1). Bound the ratio before scaling.
        if (shift >= 2) return minimum;
        if (shift <= -Real::digits - 3) return 1;
        noise = std::ldexp(noise, shift);
    }
    const double remaining = std::fma(-factor, noise, power);
    if (remaining <= 0) return minimum;
    return std::max(minimum, std::sqrt(remaining / power));
}

}  // namespace sweepglass
