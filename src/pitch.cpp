#include "pitch.hpp"
#include "complex_fft.hpp"
#include "window.hpp"

#include <algorithm>
#include <cmath>
#include <limits>
#include <stdexcept>

namespace sweepglass {

PitchDetector::PitchDetector(std::size_t size, unsigned rate, double low_hz, double high_hz,
                             double threshold)
    : size_(size), rate_(rate), low_hz_(low_hz), high_hz_(high_hz), threshold_(threshold) {
    if (!supported_window(size)) {
        throw std::invalid_argument("pitch size must be even from 16 to 65536");
    }
    if (rate == 0 || !(low_hz >= 2.0 * rate_ / static_cast<double>(size) &&
                       low_hz < high_hz && high_hz <= rate_ / 4.0 &&
                       threshold >= 0.0 && threshold <= 1.0)) {
        throw std::invalid_argument("invalid pitch range, rate or clarity threshold");
    }
    roots_.resize(covering_transform(size));
    work_.resize(2 * roots_.size());
    energy_.resize(size + 1);
    nsdf_.resize(size / 2 + 2);  // One extra lag to bracket the lowest pitch.
    peaks_.reserve(size / 4 + 1);
    complex_fft::prepare_roots(roots_);
}

void PitchDetector::autocorrelate() {
    // Zero-pad to the first radix-2 length at least twice the frame size.
    // Forward decimation in frequency leaves bins in bit-reversed order.
    complex_fft::forward(work_, roots_);
    for (auto& value : work_) {
        value = std::norm(value);
    }
    // The inverse decimation-in-time FFT consumes that same permutation.
    // Delay division by the FFT length until normalization of the needed lags.
    complex_fft::inverse(work_, roots_);
}

Pitch PitchDetector::interpolate(std::size_t lag, double angle, double sine) const {
    const double left = nsdf_[lag - 1], center = nsdf_[lag], right = nsdf_[lag + 1];
    const double period = static_cast<double>(lag);
    if (center >= 1.0 - 64.0 * std::numeric_limits<double>::epsilon()) {
        return {rate_ / period, 1.0};  // An exact repeat needs no correction.
    }
    const double curvature = center - 0.5 * (left + right);
    const double slope = 0.5 * (right - left);
    if (!(curvature > 0.0)) return {rate_ / period, center};
    double offset, height;
    if (sine > 1e-6) {
        // Fit an offset cosine through three samples. For a pure tone,
        // NSDF(1) approximates cos(angle). Unlike a parabola this recovers
        // the height of a short period lying midway between two lags.
        const double x = curvature / (1.0 - nsdf_[1]);
        const double y = slope / sine;
        offset = std::atan2(y, x) / angle;
        height = center + (std::hypot(x, y) - x);
    } else {
        offset = slope / (2.0 * curvature);
        height = center + 0.5 * slope * offset;
    }
    if (!std::isfinite(offset) || !std::isfinite(height)) return {0.0, 0.0};
    return {rate_ / (period + std::clamp(offset, -0.5, 0.5)), std::min(1.0, height)};
}

std::optional<Pitch> PitchDetector::analyze(const std::vector<double>& samples) {
    if (samples.size() != size_) {
        throw std::invalid_argument("pitch analysis needs a full frame");
    }
    long double total = 0.0L;
    for (double x : samples) {
        if (!std::isfinite(x)) throw std::invalid_argument("non-finite pitch sample");
        total += x;
    }
    const long double mean = total / size_;
    energy_[0] = 0.0L;
    for (std::size_t i = 0; i < size_; ++i) {
        const double x = static_cast<double>(samples[i] - mean);
        work_[i] = x;
        energy_[i + 1] = energy_[i] + static_cast<long double>(x) * x;
    }
    for (auto i = size_; i < work_.size(); ++i) work_[i] = 0.0;
    if (energy_[size_] < 1e-10L * size_) return std::nullopt;  // AC RMS < -100 dBFS.
    autocorrelate();
    for (std::size_t k = 0; k < nsdf_.size(); ++k) {
        // NSDF = 2*ACF / (energy of the two overlapping segments).
        // The inverse FFT length is twice the twiddle count.
        const long double denom = energy_[size_ - k] + (energy_[size_] - energy_[k]);
        nsdf_[k] = denom > 0.0L
            ? std::clamp(static_cast<double>(work_[k].real() / (roots_.size() * denom)), -1.0, 1.0)
            : 0.0;
    }

    // Strong one-sample anticorrelation (a pure period under three
    // samples) makes later peaks unsafe aliases of a very high tone.
    if (nsdf_[1] < -0.5) return std::nullopt;

    // McLeod-style key maxima. Ignore the initial zero-lag lobe, then
    // take the highest point in each positive run after the first negative.
    const auto half = size_ / 2;
    const double angle = std::acos(nsdf_[1]);
    const double sine = std::sin(angle);
    std::size_t k = 1;
    while (k <= half && nsdf_[k] >= 0.0) ++k;
    peaks_.clear();
    double best = 0.0;
    while (k <= half) {
        while (k <= half && nsdf_[k] <= 0.0) ++k;
        if (k > half) break;
        std::size_t lag = k;
        while (k <= half && nsdf_[k] > 0.0) {
            if (nsdf_[k] > nsdf_[lag]) lag = k;
            ++k;
        }
        if (nsdf_[lag] < nsdf_[lag + 1]) continue;  // Still rising at N/2.
        const Pitch candidate = interpolate(lag, angle, sine);
        if (!(candidate.clarity > 0.0) || !std::isfinite(candidate.hz) ||
            !std::isfinite(candidate.clarity)) return std::nullopt;
        peaks_.push_back(candidate);
        best = std::max(best, candidate.clarity);
    }

    // Select before range and threshold checks. A rejected period must not
    // turn into an apparently valid pitch at one of its later multiples.
    for (const Pitch& peak : peaks_) {
        if (peak.clarity < 0.97 * best) continue;
        if (peak.clarity < threshold_ || peak.hz < low_hz_ || peak.hz > high_hz_) {
            return std::nullopt;
        }
        return peak;
    }
    return std::nullopt;
}

}  // namespace sweepglass
