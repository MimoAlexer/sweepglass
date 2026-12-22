#include "mel.hpp"
#include "power.hpp"
#include "window.hpp"

#include <algorithm>
#include <array>
#include <cmath>
#include <stdexcept>

namespace sweepglass {

MelBank::MelBank(unsigned fft, unsigned rate, unsigned first_bin, unsigned last_bin,
                 unsigned window, unsigned bands)
    : half_(fft / 2), first_(first_bin), last_(last_bin),
      divisor_(3.0L * padding_factor(fft, window)) {
    constexpr unsigned max_bands = 256;
    if (!rate || first_ >= last_ || last_ > half_ || !bands || bands > max_bands) {
        throw std::invalid_argument("invalid Mel sample rate, bin selection or band count");
    }
    const double bin_hz = static_cast<double>(rate) / fft;
    std::array<double, max_bands + 2> edge{};
    edge[0] = first_ * bin_hz;
    edge[bands + 1] = last_ * bin_hz;
    const auto a = std::log1p(edge[0] / 700.0L);
    const auto b = std::log1p(edge[bands + 1] / 700.0L);
    for (unsigned i = 1; i <= bands; ++i) {
        edge[i] = static_cast<double>(700 * std::expm1(a + (b - a) * i / (bands + 1)));
    }
    filters_.reserve(bands);
    for (unsigned i = 0; i < bands; ++i) {
        filters_.push_back({edge[i], edge[i + 1], edge[i + 2], 0});
    }
    power_.resize(bands);

    // Walk ascending centers once. A bin on a shared vertex reaches one
    // triangle's peak and has zero weight in either neighboring triangle.
    // Both outer endpoints are zero by construction.
    weights_.reserve(last_ - first_ - 1);
    unsigned i = 0;
    for (unsigned k = first_ + 1; k < last_; ++k) {
        const auto hz = k * bin_hz;
        while (i < bands && hz >= edge[i + 1]) ++i;
        const auto width = edge[i + 1] - edge[i];
        const auto falling = i ? (edge[i + 1] - hz) / width : 0.0;
        const auto rising = i < bands ? (hz - edge[i]) / width : 0.0;
        if (falling > 0) ++filters_[i - 1].bins;
        if (rising > 0) ++filters_[i].bins;
        weights_.push_back({i, falling, rising});
    }
}

const std::vector<long double>& MelBank::analyze(const std::vector<double>& amplitudes) {
    if (amplitudes.size() != half_ + 1) throw std::invalid_argument("wrong spectrum length for Mel bands");
    for (unsigned k = first_; k <= last_; ++k) {
        if (!std::isfinite(amplitudes[k]) || amplitudes[k] < 0) {
            throw std::invalid_argument("invalid Mel amplitude");
        }
    }

    std::fill(power_.begin(), power_.end(), 0.0L);
    unsigned k = first_ + 1;
    for (const auto& split : weights_) {
        const auto power = hann_weight(amplitudes[k], k, half_);
        if (split.falling > 0) power_[split.edge - 1] += split.falling * power;
        if (split.rising > 0) power_[split.edge] += split.rising * power;
        ++k;
    }
    // The common Hann and padding normalization commutes with each sum.
    for (auto& value : power_) value /= divisor_;
    return power_;
}

}  // namespace sweepglass
