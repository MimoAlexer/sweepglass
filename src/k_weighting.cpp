#include "k_weighting.hpp"

#include <cmath>
#include <stdexcept>

namespace sweepglass {

KWeighting::KWeighting(unsigned rate) {
    if (rate < 8000 || rate > 384000) {
        throw std::invalid_argument("K-weighting requires a sample rate of 8000 to 384000 Hz");
    }

    // De Man shelf and high-pass biquads, separately prewarped for this rate.
    const auto radians = std::acos(-1.0L) / rate;
    const auto k = std::tan(1681.974450955533L * radians);
    const auto damping = k / 0.7071752369554196L;
    const auto vh = std::pow(10.0L, 3.999843853973347L / 20);
    const auto vb = std::pow(vh, 0.4996667741545416L);
    const auto a0 = 1 + damping + k * k;
    b0_ = (vh + vb * damping + k * k) / a0;
    b1_ = 2 * (k * k - vh) / a0;
    b2_ = (vh - vb * damping + k * k) / a0;
    a1_ = 2 * (k * k - 1) / a0;
    a2_ = (1 - damping + k * k) / a0;

    const auto h = std::tan(38.13547087602444L * radians);
    const auto decay = h / 0.5003270373238773L;
    const auto denominator = 1 + decay + h * h;
    hp_a2_ = (1 - decay + h * h) / denominator;
    // Compute 1 + a1 + a2 directly to avoid cancellation at high rates.
    hp_sum_ = 4 * h * h / denominator;
}

double KWeighting::filter(double input) {
    if (!(std::abs(input) <= 1)) throw std::invalid_argument("invalid K-weighting sample");

    // The unscaled high-pass numerator [1,-2,1] is two first differences.
    // One commutes through the shelf, so constant input drives it with
    // exact zeros after the initial step. The shelf uses transposed form II.
    const auto delta = input - previous_;
    previous_ = input;
    const auto shelf = b0_ * delta + shelf_1_;
    shelf_1_ = b1_ * delta - a1_ * shelf + shelf_2_;
    shelf_2_ = b2_ * delta - a2_ * shelf;

    // Store the high-pass output and its first difference. Substituting
    // step[n-1] = y[n-1] - y[n-2] recovers the ordinary biquad recursion.
    step_ = (shelf - last_shelf_) + hp_a2_ * step_ - hp_sum_ * output_;
    last_shelf_ = shelf;
    output_ += step_;
    return static_cast<double>(output_);
}

}  // namespace sweepglass
