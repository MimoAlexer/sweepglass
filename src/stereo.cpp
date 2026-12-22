#include "stereo.hpp"

#include <algorithm>
#include <cmath>
#include <stdexcept>

namespace sweepglass {

StereoFeatures stereo_features(const std::vector<double>& left,
                               const std::vector<double>& right, std::size_t valid) {
    if (valid > left.size() || valid > right.size()) {
        throw std::invalid_argument("stereo frame shorter than its valid sample count");
    }
    StereoFeatures result{};
    if (valid == 0) return result;

    // Translate before averaging. This preserves a few PCM32 counts of
    // variation on a large DC offset and gives exactly zero for constants.
    const long double origin_l = left[0], origin_r = right[0];
    long double sum_l = 0, sum_r = 0;
    long double energy_l = 0, energy_r = 0, energy_m = 0, energy_s = 0;
    for (std::size_t i = 0; i < valid; ++i) {
        const long double l = left[i], r = right[i];
        if (!std::isfinite(l) || !std::isfinite(r)) {
            throw std::invalid_argument("non-finite stereo sample");
        }
        sum_l += l - origin_l;
        sum_r += r - origin_r;
        // Form both signals directly. Deriving side power by subtracting
        // large channel energies would lose nearly identical-channel detail.
        const long double m = (l + r) * 0.5L;
        const long double s = (l - r) * 0.5L;
        energy_l += l * l;
        energy_r += r * r;
        energy_m += m * m;
        energy_s += s * s;
    }

    const auto rms = [valid](long double energy) {
        return static_cast<double>(std::sqrt(energy / valid));
    };
    result.left_rms = rms(energy_l);
    result.right_rms = rms(energy_r);
    result.mid_rms = rms(energy_m);
    result.side_rms = rms(energy_s);
    const long double total = energy_m + energy_s;
    if (total > 0) result.side_fraction = static_cast<double>(energy_s / total);

    const long double mean_l = sum_l / valid, mean_r = sum_r / valid;
    long double variance_l = 0, variance_r = 0, covariance = 0;
    for (std::size_t i = 0; i < valid; ++i) {
        const long double x = (left[i] - origin_l) - mean_l;
        const long double y = (right[i] - origin_r) - mean_r;
        variance_l += x * x;
        variance_r += y * y;
        covariance += x * y;
    }
    if (variance_l > 0 && variance_r > 0) {
        const long double r = covariance / (std::sqrt(variance_l) * std::sqrt(variance_r));
        result.correlation = static_cast<double>(std::clamp(r, -1.0L, 1.0L));
    }
    return result;
}

}  // namespace sweepglass
