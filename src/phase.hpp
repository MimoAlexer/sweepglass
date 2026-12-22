#pragma once

#include <complex>
#include <optional>
#include <vector>

namespace sweepglass {

struct PhaseBin {
    std::optional<double> phase_rad, instant_hz;
};

// Consume consecutive full one-sided spectra on a fixed FFT grid.
// Phase is relative to the frame start in (-pi, pi]. Frequency uses the
// previous resolved phase at the same bin. Missing phases break continuity.
class PhaseMeter {
public:
    PhaseMeter(unsigned fft, unsigned hop, unsigned rate);
    // Reuses the returned vector on the next successful update.
    const std::vector<PhaseBin>& update(const std::vector<std::complex<double>>& coefficients);

private:
    unsigned fft_, hop_, rate_;
    std::vector<double> expected_, magnitudes_;
    std::vector<PhaseBin> bins_;
};

}  // namespace sweepglass
