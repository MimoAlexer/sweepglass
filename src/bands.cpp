#include "bands.hpp"
#include "power.hpp"
#include "window.hpp"

#include <algorithm>
#include <cmath>
#include <limits>
#include <stdexcept>

namespace sweepglass {

OctaveBands::OctaveBands(unsigned fft, unsigned rate, unsigned first_bin, unsigned last_bin,
                         unsigned window, unsigned divisions)
    : half_(fft / 2), divisions_(divisions), padding_(padding_factor(fft, window)) {
    if (!rate || first_bin > last_bin || last_bin > half_) {
        throw std::invalid_argument("invalid octave band rate or bin selection");
    }
    if (divisions != 1 && divisions != 3 && divisions != 6 && divisions != 12 && divisions != 24) {
        throw std::invalid_argument("expected 1, 3, 6, 12 or 24 divisions per octave");
    }
    if (!first_bin) bands_.push_back({std::nullopt, 0, 0});
    for (unsigned k = std::max(1u, first_bin); k <= last_bin; ++k) {
        // Bin centers increase monotonically. Store runs of matching indices
        // once so updates need neither logarithms nor a per-bin lookup table.
        const long double hz = static_cast<long double>(k) * rate / fft;
        const int index = static_cast<int>(std::floor(divisions * std::log2(hz / 1000.0L) + 0.5L));
        if (bands_.empty() || bands_.back().index != index) {
            bands_.push_back({index, k, k});
        } else {
            bands_.back().last = k;
        }
    }
}

void OctaveBands::Sum::add(long double x) {
    const long double adjusted = x - correction;
    const long double next = value + adjusted;
    correction = (next - value) - adjusted;
    value = next;
}

void OctaveBands::update(const std::vector<double>& amplitudes) {
    if (amplitudes.size() != half_ + 1) {
        throw std::invalid_argument("wrong spectrum length for octave bands");
    }
    if (frames_ == std::numeric_limits<std::uint64_t>::max()) {
        throw std::overflow_error("octave band frame counter exhausted");
    }
    // Reject the entire update before changing a band's accumulated history.
    for (unsigned k = bands_.front().first; k <= bands_.back().last; ++k) {
        if (!std::isfinite(amplitudes[k]) || amplitudes[k] < 0) {
            throw std::invalid_argument("invalid octave band amplitude");
        }
    }
    for (auto& band : bands_) {
        Sum frame;
        for (unsigned k = band.first; k <= band.last; ++k) {
            frame.add(hann_weight(amplitudes[k], k, half_));
        }
        // The peak is the largest simultaneous group power. Keep the first
        // exact tie and defer the common Hann and padding scale until output.
        if (frame.value > band.maximum) {
            band.maximum = frame.value;
            band.frame = frames_;
        }
        band.total.add(frame.value);
    }
    ++frames_;
}

BandSummary OctaveBands::at(std::size_t row) const {
    const auto& band = bands_.at(row);
    if (!frames_) throw std::logic_error("no spectra supplied for octave bands");
    const auto hz = [&](long double offset) {
        if (!band.index) return 0.0;
        return static_cast<double>(1000.0L * std::exp2((*band.index + offset) / divisions_));
    };
    const long double divisor = 3.0L * padding_;
    return {band.index, hz(0), hz(-0.5L), hz(0.5L), band.first, band.last,
            static_cast<double>(band.total.value / (divisor * frames_)),
            static_cast<double>(band.maximum / divisor), band.frame};
}

}  // namespace sweepglass
