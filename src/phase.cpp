#include "phase.hpp"

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <limits>
#include <stdexcept>

namespace sweepglass {
namespace {

const double pi = std::acos(-1.0);
const double turn = 2 * pi;
constexpr double tolerance = 256 * std::numeric_limits<double>::epsilon();

}  // namespace

PhaseMeter::PhaseMeter(unsigned fft, unsigned hop, unsigned rate)
    : fft_(fft), hop_(hop), rate_(rate) {
    if (fft < 16 || fft > 65536 || (fft & (fft - 1)) != 0 || !hop || hop > fft || !rate) {
        throw std::invalid_argument("invalid phase FFT size, hop or sample rate");
    }
    bins_.resize(fft / 2 + 1);
    expected_.resize(bins_.size());
    magnitudes_.resize(bins_.size());
    for (unsigned k = 0; k <= fft / 2; ++k) {
        // Reduce before conversion. Every resulting fraction of a cycle
        // is exact in binary because the FFT size is a power of two.
        const auto remainder = (std::uint64_t{k} * hop) % fft;
        expected_[k] = static_cast<double>(remainder) / fft;
    }
}

const std::vector<PhaseBin>& PhaseMeter::update(
    const std::vector<std::complex<double>>& coefficients) {
    if (coefficients.size() != bins_.size()) {
        throw std::invalid_argument("wrong spectrum length for phase measurement");
    }

    // Validate the entire frame, including bins outside the output crop,
    // before changing any prior phase or published measurement.
    double maximum = 0;
    for (unsigned k = 0; k <= fft_ / 2; ++k) {
        const double magnitude = std::abs(coefficients[k]);
        if (!std::isfinite(magnitude)) throw std::invalid_argument("non-finite phase coefficient");
        magnitudes_[k] = magnitude;
        maximum = std::max(maximum, magnitude);
    }

    const double floor = tolerance * maximum;
    for (unsigned k = 0; k <= fft_ / 2; ++k) {
        auto& bin = bins_[k];
        const auto previous = bin.phase_rad;
        bin = {};
        if (magnitudes_[k] <= floor) continue;

        double phase = std::arg(coefficients[k]);
        if (phase == -pi) phase = pi;  // Including a negative signed imaginary zero.
        bin.phase_rad = phase;
        if (!previous || !k || k == fft_ / 2) continue;

        // Wrap the residual in cycles. The two possible directions at
        // half a turn give equally plausible frequencies, so omit the fit.
        const double delta = (phase - *previous) / turn - expected_[k];
        const double residual = delta - std::round(delta);
        if ((0.5 - std::abs(residual)) * turn <= 1e-12) continue;
        const double frequency = static_cast<double>(k) / fft_ + residual / hop_;
        if (frequency >= 0.0 && frequency <= 0.5) bin.instant_hz = frequency * rate_;
    }
    return bins_;
}

}  // namespace sweepglass
