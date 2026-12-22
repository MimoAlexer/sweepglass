#include "band_frame.hpp"
#include "window.hpp"
#include "noise_profile.hpp"
#include "complex_fft.hpp"

#include <algorithm>
#include <cmath>
#include <stdexcept>

namespace sweepglass {

BandFrame::BandFrame(std::size_t fft, unsigned first, unsigned last, std::size_t window,
                     NoiseReduction reduction)
    : factor_(reduction.factor), minimum_(reduction.minimum) {
    window = hann_length(fft, window);
    if (first > last || last > fft / 2) {
        throw std::invalid_argument("invalid band FFT bin range");
    }
    window_.resize(window);
    weights_.resize(window);
    output_.resize(window);
    const double step = std::acos(-1.0) / static_cast<double>(window);
    for (std::size_t i = 0; i < window; ++i) {
        // sin²(pi*i/M) avoids cancellation near either end of the Hann.
        const auto distance = std::min(i, window - i);
        const double s = std::sin(step * static_cast<double>(distance));
        window_[i] = s * s;
        weights_[i] = window_[i] * window_[i];
    }
    std::vector<std::uint16_t> reversed;
    if (reduction.power) {
        if (reduction.power->size() != fft / 2 + 1) {
            throw std::invalid_argument("noise reference must match the FFT grid");
        }
        for (double p : *reduction.power) {
            if (!(p >= 0 && std::isfinite(p))) throw std::invalid_argument("invalid noise reference power");
        }
        // Validate scalar controls even when all selected powers are zero.
        (void)noise_gain(0, 0, factor_, minimum_);
        reversed.resize(fft);
    } else if (first == 0 && last == fft / 2) {
        return;
    }

    work_.resize(fft);
    roots_.resize(fft / 2);
    complex_fft::prepare_roots(roots_);
    muted_.reserve(fft);
    std::size_t bin = 0;
    for (std::size_t slot = 0; slot < fft; ++slot) {
        // Both k and N-k refer to the same one-sided bin. DC and Nyquist
        // each occur once. Surviving complex values keep their original gain.
        if (!reversed.empty()) reversed[bin] = static_cast<std::uint16_t>(slot);
        const auto folded = std::min(bin, fft - bin);
        if (folded < first || folded > last) muted_.push_back(static_cast<std::uint16_t>(slot));

        // Increment the bit-reversed bin number from its high bit downward.
        std::size_t bit = fft / 2;
        while (bin & bit) {
            bin ^= bit;
            bit >>= 1;
        }
        bin ^= bit;
    }
    if (reduction.power) {
        noise_.reserve(last - first + 1);
        for (auto k = first; k <= last; ++k) {
            const double p = (*reduction.power)[k];
            if (p > 0) noise_.push_back({reversed[k], reversed[k ? fft - k : 0], p});
        }
    }
}

const std::vector<double>& BandFrame::apply(const std::vector<double>& input) {
    const auto n = weights_.size();
    if (input.size() != n) throw std::invalid_argument("band filter needs a full frame");
    for (double x : input) {
        if (!(x >= -1 && x <= 1)) throw std::invalid_argument("band sample outside normalized range");
    }
    if (muted_.empty() && noise_.empty()) {
        // With the entire spectrum retained, the FFT pair reduces to identity.
        for (std::size_t i = 0; i < n; ++i) output_[i] = input[i] * weights_[i];
        return output_;
    }
    for (std::size_t i = 0; i < n; ++i) work_[i] = input[i] * window_[i];
    std::fill_n(work_.data() + n, work_.size() - n, 0.0);
    complex_fft::forward(work_, roots_);
    for (const auto slot : muted_) work_[slot] = 0.0;
    // Apply one real gain to a conjugate pair. DC and Nyquist each occupy
    // one slot, so they must not receive the same gain a second time.
    for (const auto& bin : noise_) {
        auto& positive = work_[bin.positive];
        const auto gain = noise_gain(std::norm(positive), bin.reference, factor_, minimum_);
        positive *= gain;
        if (bin.positive != bin.negative) work_[bin.negative] *= gain;
    }
    complex_fft::inverse(work_, roots_);
    const double scale = 1.0 / static_cast<double>(work_.size());
    for (std::size_t i = 0; i < n; ++i) {
        output_[i] = (work_[i].real() * scale) * window_[i];
    }
    return output_;
}

}  // namespace sweepglass
