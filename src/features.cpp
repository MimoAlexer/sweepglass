#include "features.hpp"
#include "power.hpp"
#include "window.hpp"

#include <algorithm>
#include <cmath>
#include <stdexcept>

namespace sweepglass {
namespace {

// Parseval for coherent-gain-corrected amplitudes. Divide the sum by
// three for Hann energy and by N/M for the denser zero-padded bin grid.
long double weight(const std::vector<double>& amplitudes, std::size_t k) {
    return hann_weight(amplitudes[k], k, amplitudes.size() - 1);
}

}  // namespace

double band_power(const std::vector<double>& amplitudes, std::size_t first_bin, std::size_t last_bin,
                  std::size_t window) {
    if (first_bin > last_bin || last_bin >= amplitudes.size()) {
        throw std::invalid_argument("invalid band power range");
    }
    long double total = 0;
    for (auto k = first_bin; k <= last_bin; ++k) total += weight(amplitudes, k);
    const auto padding = padding_factor(2 * (amplitudes.size() - 1), window);
    return static_cast<double>(total / (3.0L * padding));
}

Features features(const std::vector<double>& samples, std::size_t valid,
                  const std::vector<double>& amplitudes, unsigned rate,
                  std::size_t first_bin, std::size_t last_bin) {
    if (!supported_window(samples.size()) || valid > samples.size()) {
        throw std::invalid_argument("invalid feature frame, sample rate or bin range");
    }
    auto result = spectral_features(amplitudes, static_cast<unsigned>(samples.size()),
                                    rate, first_bin, last_bin);
    long double squares = 0.0L;
    for (std::size_t i = 0; i < valid; ++i) {
        const double x = samples[i];
        squares += static_cast<long double>(x) * x;
        result.peak = std::max(result.peak, std::abs(x));
    }
    if (valid != 0) {
        result.rms = static_cast<double>(std::sqrt(squares / valid));
    }
    return result;
}

Features spectral_features(const std::vector<double>& amplitudes, unsigned window, unsigned rate,
                           std::size_t first_bin, std::size_t last_bin) {
    if (amplitudes.empty() || !supported_window(window) || rate == 0 ||
        first_bin > last_bin || last_bin >= amplitudes.size()) {
        throw std::invalid_argument("invalid feature frame, sample rate or bin range");
    }
    const auto half = amplitudes.size() - 1;
    const auto n = 2 * half;
    const auto padding = padding_factor(n, window);
    Features result{};

    // Keep the common factor of three out of the moments.
    long double total = 0.0L;
    long double moment = 0.0L;
    long double log_sum = 0.0L;
    bool has_zero = false;
    for (std::size_t k = first_bin; k <= last_bin; ++k) {
        const long double q = weight(amplitudes, k);
        total += q;
        moment += q * (k - first_bin);
        if (amplitudes[k] == 0.0) {
            has_zero = true;
        } else if (!has_zero) {
            // Take the logarithm before squaring to retain tiny positive bins.
            log_sum += 2.0L * std::log(static_cast<long double>(amplitudes[k]));
            if (k == 0 || k == half) {
                log_sum += std::log(2.0L);
            }
        }
    }
    result.band_power = static_cast<double>(total / (3.0L * padding));
    if (result.band_power == 0.0) {
        return result;
    }

    // Center the second pass in bin coordinates. Subtracting large squared
    // frequencies loses precision when energy occupies a narrow high band.
    const long double mean = moment / total;
    const long double hz = static_cast<long double>(rate) / n;
    result.centroid_hz = static_cast<double>((first_bin + mean) * hz);
    long double variance_sum = 0.0L;
    long double cumulative = 0.0L;
    for (std::size_t k = first_bin; k <= last_bin; ++k) {
        const long double q = weight(amplitudes, k);
        const long double distance = (k - first_bin) - mean;
        variance_sum += q * distance * distance;
        cumulative += q;
        if (!result.rolloff_hz && 20.0L * cumulative >= 17.0L * total) {
            result.rolloff_hz = static_cast<double>(k * hz);
        }
    }
    result.bandwidth_hz = static_cast<double>(std::sqrt(variance_sum / total) * hz);

    const long double count = last_bin - first_bin + 1;
    if (has_zero) {
        result.flatness = 0.0;
    } else if (first_bin == last_bin) {
        result.flatness = 1.0;
    } else {
        const long double ratio = std::exp(log_sum / count - std::log(total / count));
        result.flatness = static_cast<double>(std::min(1.0L, ratio));
    }
    return result;
}

}  // namespace sweepglass
