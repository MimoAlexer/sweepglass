#include "gain_plan.hpp"

#include <algorithm>
#include <cmath>
#include <stdexcept>

namespace sweepglass {

GainPlan plan_gain(std::optional<double> integrated_lufs, double true_peak,
                   double target_lufs, double ceiling_dbtp) {
    if (!(target_lufs >= -70 && target_lufs <= 0 && ceiling_dbtp >= -30 && ceiling_dbtp <= 0)) {
        throw std::invalid_argument("invalid loudness target or true peak ceiling");
    }
    // Reconstructed peaks may exceed unity even on normalized source audio.
    if (!std::isfinite(true_peak) || true_peak < 0) throw std::invalid_argument("invalid true peak");
    if (integrated_lufs && !(true_peak > 0 && *integrated_lufs >= -70 && *integrated_lufs <= 40)) {
        throw std::invalid_argument("invalid integrated loudness or missing true peak");
    }

    GainPlan plan{};
    plan.target_lufs = target_lufs;
    plan.ceiling_dbtp = ceiling_dbtp;
    if (true_peak > 0) plan.input_peak_dbtp = 20 * std::log10(true_peak);
    if (!integrated_lufs) return plan;

    const double requested = target_lufs - *integrated_lufs;
    const double limit = ceiling_dbtp - *plan.input_peak_dbtp;
    const double gain = std::min(requested, limit);
    plan.requested_gain_db = requested;
    plan.peak_limit_db = limit;
    plan.peak_limited = limit < requested;
    plan.gain_db = gain;

    // At the cap, divide amplitudes directly to avoid a dB round trip.
    // Even a nominal tie can round above the ceiling after multiplication.
    const double ceiling = std::pow(10.0, ceiling_dbtp / 20);
    double linear = plan.peak_limited ? ceiling / true_peak : std::pow(10.0, gain / 20);
    if (linear * true_peak > ceiling) {
        linear = ceiling / true_peak;
        if (linear * true_peak > ceiling) linear = std::nextafter(linear, 0.0);
    }
    if (!(linear > 0 && std::isfinite(linear) && linear * true_peak <= ceiling)) {
        throw std::overflow_error("cannot represent ceiling-safe linear gain");
    }
    plan.gain_linear = linear;
    plan.estimated_lufs = plan.peak_limited ? std::min(target_lufs, *integrated_lufs + gain) : target_lufs;
    plan.estimated_peak_dbtp = plan.peak_limited ? ceiling_dbtp
                                                : std::min(ceiling_dbtp, *plan.input_peak_dbtp + gain);
    return plan;
}

}  // namespace sweepglass
