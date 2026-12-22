#pragma once

#include <cstddef>
#include <optional>
#include <vector>

namespace sweepglass {

struct Estimate {
    double offset;     // Fractional bins relative to the selected peak, in [-0.5, 0.5].
    double amplitude;  // Linear peak amplitude corrected for the Hann response.
};

// Three-bin interpolation for a single, approximately stationary sinusoid.
// A plausible fit cannot rule out multiple unresolved tones.
class HannEstimator {
public:
    // A zero window uses all fft samples. Otherwise pass an even length
    // from 16 to fft. Sample the lobe at the nearest integer to fft/window
    // displayed bins on either side of the peak.
    explicit HannEstimator(std::size_t fft, std::size_t window = 0);

    // Pass the full one-sided linear spectrum. A missing value means retain
    // the measured bin without claiming a sub-bin estimate.
    std::optional<Estimate> estimate(const std::vector<double>& amplitudes,
                                     std::size_t bin) const;

private:
    double response(double d) const;
    struct Sides { double imbalance, sum; };
    Sides sides(double offset) const;
    std::optional<Estimate> fractional_fit(double left, double center, double right) const;

    std::size_t half_, stride_, guard_;
    double step_, spacing_, max_imbalance_ = 0;
    double h_;
    double sin_h_;
    double sin_2h_;
    double cos_2h_;
};

}  // namespace sweepglass
