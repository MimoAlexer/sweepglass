#include "psd.hpp"
#include "power.hpp"
#include "window.hpp"

#include <cmath>
#include <limits>
#include <stdexcept>

namespace sweepglass {

Welch::Welch(unsigned fft, unsigned rate, unsigned first_bin, unsigned last_bin, unsigned window)
    : half_(fft / 2), first_(first_bin), last_(last_bin), padding_(padding_factor(fft, window)) {
    if (rate == 0 || first_ > last_ || last_ > half_) {
        throw std::invalid_argument("invalid Welch FFT size, rate or bin range");
    }
    bin_hz_ = static_cast<double>(rate) / fft;
    bins_.resize(last_ - first_ + 1);
}

void Welch::update(const std::vector<double>& amplitudes) {
    if (amplitudes.size() != half_ + 1) {
        throw std::invalid_argument("wrong spectrum length for Welch averaging");
    }
    if (frames_ == std::numeric_limits<std::uint64_t>::max()) {
        throw std::overflow_error("Welch frame counter exhausted");
    }
    // Validate the entire selection before changing any accumulator.
    for (unsigned k = first_; k <= last_; ++k) {
        if (!std::isfinite(amplitudes[k]) || amplitudes[k] < 0.0) {
            throw std::invalid_argument("invalid Welch amplitude");
        }
    }
    for (unsigned k = first_; k <= last_; ++k) {
        auto& bin = bins_[k - first_];
        const double a = amplitudes[k];
        if (a > bin.maximum) {
            bin.maximum = a;
            bin.frame = frames_;
        }
        // Kahan summation preserves quiet contributions after loud frames.
        const long double adjusted = hann_weight(a, k, half_) - bin.correction;
        const long double total = bin.sum + adjusted;
        bin.correction = (total - bin.sum) - adjusted;
        bin.sum = total;
    }
    ++frames_;
}

const Welch::Accumulator& Welch::accumulator(unsigned absolute_bin) const {
    if (absolute_bin < first_ || absolute_bin > last_) {
        throw std::out_of_range("bin outside Welch selection");
    }
    if (!frames_) throw std::logic_error("no spectra supplied for Welch averaging");
    return bins_[absolute_bin - first_];
}

double Welch::rms_amplitude(unsigned absolute_bin) const {
    const auto& bin = accumulator(absolute_bin);
    // Remove only the endpoint weight. Working from the compensated sum
    // avoids rounding through the normalized mean power or density.
    const long double weight = hann_weight(1.0, absolute_bin, half_);
    return static_cast<double>(std::sqrt(bin.sum / (weight * frames_)));
}

PsdBin Welch::at(unsigned absolute_bin) const {
    const auto& bin = accumulator(absolute_bin);
    // hann_weight accounts for the single-sided endpoints. Divide out
    // the periodic Hann factor of three, grid padding and all frames, including silence.
    const double mean = static_cast<double>(bin.sum / (3.0L * frames_ * padding_));
    const double density = mean / bin_hz_;
    const double db = density > 0.0 ? 10.0 * std::log10(density)
                                   : -std::numeric_limits<double>::infinity();
    return {mean, density, db, bin.maximum, bin.frame};
}

}  // namespace sweepglass
