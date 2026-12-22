#pragma once

#include <optional>
#include <vector>

namespace sweepglass {

// Differences of square-root bin powers in RMS units. A zero rise has
// no dominant bin. Only consult rise_bin when rise is positive.
struct Flux {
    double rise, fall;
    unsigned rise_bin;
};

class FluxMeter {
public:
    FluxMeter(unsigned fft, unsigned window, unsigned first, unsigned last);
    // The first frame establishes a baseline and returns no measurement.
    std::optional<Flux> update(const std::vector<double>& amplitudes);

private:
    unsigned half_, first_, last_;
    long double divisor_;
    std::vector<double> previous_;
    bool ready_ = false;
};

}  // namespace sweepglass
