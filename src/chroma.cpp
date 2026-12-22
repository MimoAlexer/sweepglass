#include "chroma.hpp"
#include "power.hpp"
#include "window.hpp"

#include <algorithm>
#include <cmath>
#include <stdexcept>

namespace sweepglass {
namespace {

// The binary exponents in log2(f) - log2(A4) contribute only whole
// octaves. Drop them up front to keep the subtraction accurate, even
// when f / A4 would overflow or underflow the floating-point range.
long double log_mantissa(long double frequency) {
    int exponent;
    return std::log2(std::frexp(frequency, &exponent));
}

}  // namespace

Chroma::Chroma(unsigned fft, unsigned rate, unsigned first_bin, unsigned last_bin,
               unsigned window, double a4_hz)
    : half_(fft / 2), first_(first_bin), last_(last_bin),
      divisor_(3.0L * padding_factor(fft, window)) {
    if (!rate || first_ > last_ || last_ > half_ || !std::isfinite(a4_hz) || a4_hz <= 0) {
        throw std::invalid_argument("invalid chroma sample rate, bin selection or A4 tuning");
    }
    const auto reference = log_mantissa(a4_hz);
    const long double bin_hz = static_cast<long double>(rate) / fft;
    const unsigned start = std::max(first_, 1u);
    splits_.reserve(last_ + 1 - start);
    for (unsigned k = start; k <= last_; ++k) {
        // Without the octave shift this representative stays in (57, 81).
        const auto pitch = 69 + 12 * (log_mantissa(k * bin_hz) - reference);
        const auto nearest = static_cast<unsigned>(std::floor(pitch + 0.5L));
        const auto neighbor = pitch < nearest ? nearest - 1 : nearest + 1;
        splits_.push_back({nearest % 12, neighbor % 12,
                           static_cast<double>(std::abs(pitch - nearest))});
    }
}

std::array<long double, 12> Chroma::analyze(const std::vector<double>& amplitudes) const {
    if (amplitudes.size() != half_ + 1) throw std::invalid_argument("wrong spectrum length for chroma");
    std::array<long double, 12> result{};
    auto split = splits_.begin();
    for (unsigned k = first_; k <= last_; ++k) {
        const auto amplitude = amplitudes[k];
        if (!std::isfinite(amplitude) || amplitude < 0) throw std::invalid_argument("invalid chroma amplitude");
        if (!k) continue;
        const auto power = hann_weight(amplitude, k, half_);
        // Subtract only the smaller contribution to avoid cancellation.
        const auto share = power * split->fraction;
        result[split->nearest] += power - share;
        result[split->neighbor] += share;
        ++split;
    }
    for (auto& value : result) value /= divisor_;
    return result;
}

}  // namespace sweepglass
