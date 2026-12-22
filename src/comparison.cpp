#include "comparison.hpp"
#include "window.hpp"

#include <cmath>
#include <stdexcept>

namespace sweepglass {

Comparison::Comparison(unsigned fft, unsigned rate, unsigned first, unsigned last, unsigned window)
    : pair_(fft, rate, first, last, window), residual_(fft, rate, first, last, window),
      spectrum_(fft, window), reference_(fft / 2 + 1), difference_(hann_length(fft, window)) {}

void Comparison::observe(const std::vector<std::complex<double>>& input_coefficients,
                         const std::vector<double>& input_samples,
                         const std::vector<double>& reference_samples) {
    if (input_coefficients.size() != reference_.size() || input_samples.size() != difference_.size()
        || reference_samples.size() != difference_.size()) {
        throw std::invalid_argument("wrong frame length for spectral comparison");
    }

    // Subtract before windowing so a one-code difference on a loud common
    // signal survives. The residual may reach either +2 or -2. Never clip it.
    for (std::size_t i = 0; i < difference_.size(); ++i) {
        const double x = input_samples[i], r = reference_samples[i];
        if (!(std::abs(x) <= 1.0 && std::abs(r) <= 1.0)) {
            throw std::invalid_argument("expected normalized samples for spectral comparison");
        }
        difference_[i] = x - r;
    }

    spectrum_.coefficients(reference_samples, reference_);
    const auto& amplitudes = spectrum_.analyze(difference_);
    // Coherence validates both complete spectra before either accumulator
    // advances. The bounded residual above always gives finite amplitudes.
    pair_.update(reference_, input_coefficients);
    residual_.update(amplitudes);
}

ComparisonBin Comparison::at(unsigned k) const {
    const auto pair = pair_.at(k);
    ComparisonBin result{pair.left_psd, pair.right_psd, residual_.at(k).psd_per_hz,
                         std::nullopt, pair.coherence, pair.phase_deg};
    // Either observable certifies that BOTH bins pass the whole-spectrum
    // resolution guard. Zero coherence is still a resolved measurement.
    if (pair.left_psd > 0 && pair.right_psd > 0 && (pair.phase_deg || pair.coherence)) {
        result.change_db = 10.0 * (std::log10(pair.right_psd) - std::log10(pair.left_psd));
    }
    return result;
}

}  // namespace sweepglass
