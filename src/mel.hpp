#pragma once

#include <vector>

namespace sweepglass {

struct MelBand {
    double lower_hz, center_hz, upper_hz;
    unsigned bins;  // Number of FFT bin centers with strictly positive weight.
};

// Uniform spacing in Mel coordinates, triangular weights linear in Hz.
// Each filter has unit peak height. Empty filters stay in the output grid.
class MelBank {
public:
    MelBank(unsigned fft, unsigned rate, unsigned first_bin, unsigned last_bin,
            unsigned window, unsigned bands);
    const std::vector<MelBand>& filters() const { return filters_; }

    // Consume a full one-sided Spectrum amplitude vector. The returned
    // weighted mean-square values are overwritten by the next analysis.
    const std::vector<long double>& analyze(const std::vector<double>& amplitudes);

private:
    struct Split {
        unsigned edge;  // Between edge and edge+1, filters edge-1 and edge overlap.
        double falling, rising;
    };

    unsigned half_, first_, last_;
    long double divisor_;
    std::vector<Split> weights_;
    std::vector<MelBand> filters_;
    std::vector<long double> power_;
};

}  // namespace sweepglass
