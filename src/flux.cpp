#include "flux.hpp"
#include "power.hpp"
#include "window.hpp"

#include <algorithm>
#include <cmath>
#include <stdexcept>

namespace sweepglass {

FluxMeter::FluxMeter(unsigned fft, unsigned window, unsigned first, unsigned last)
    : half_(fft / 2), first_(first), last_(last), divisor_(3.0L * padding_factor(fft, window)) {
    if (last > half_ || first > last) {
        throw std::invalid_argument("invalid spectral flux bin selection");
    }
    previous_.resize(last - first + 1);
}

std::optional<Flux> FluxMeter::update(const std::vector<double>& amplitudes) {
    if (amplitudes.size() != half_ + 1) {
        throw std::invalid_argument("wrong spectral flux input length");
    }
    for (auto k = first_; k <= last_; ++k) {
        if (amplitudes[k] < 0 || !std::isfinite(amplitudes[k])) {
            throw std::invalid_argument("invalid spectral flux amplitude");
        }
    }
    if (!ready_) {
        std::copy_n(amplitudes.begin() + first_, previous_.size(), previous_.begin());
        ready_ = true;
        return std::nullopt;
    }

    // The scale of sqrt(power) is fixed for each bin. Subtract first
    // to avoid a square root per bin and preserve small differences.
    long double rise = 0, fall = 0, maximum = 0;
    unsigned bin = 0;
    for (auto k = first_; k <= last_; ++k) {
        auto& previous = previous_[k - first_];
        const double delta = amplitudes[k] - previous;
        previous = amplitudes[k];
        const auto weight = hann_weight(delta, k, half_);
        if (delta > 0) {
            rise += weight;
            if (weight > maximum) {
                maximum = weight;
                bin = k;
            }
        } else {
            fall += weight;
        }
    }
    return Flux{static_cast<double>(std::sqrt(rise / divisor_)),
                static_cast<double>(std::sqrt(fall / divisor_)), bin};
}

}  // namespace sweepglass
