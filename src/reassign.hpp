#pragma once

#include <complex>
#include <cstdint>
#include <vector>

namespace sweepglass {

struct Reassigned {
    double sample_offset, frequency_hz;  // Relative to the window start.
    bool valid;
};

// Use the original unwindowed frame and the corresponding one-sided
// coherent-gain coefficients from Spectrum::analyze. Coordinates are
// intentionally unclipped. The caller selects reliable bins and bounds.
class Reassignment {
public:
    Reassignment(unsigned fft, unsigned window, unsigned rate);
    // Output storage is reused on the next successful estimate.
    const std::vector<Reassigned>& estimate(
        const std::vector<double>& input,
        const std::vector<std::complex<double>>& coefficients);

private:
    unsigned fft_, window_, rate_;
    std::vector<std::uint16_t> reversed_;
    std::vector<std::complex<double>> roots_, weights_, work_;
    std::vector<Reassigned> result_;
};

}  // namespace sweepglass
