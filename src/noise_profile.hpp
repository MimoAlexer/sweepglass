#pragma once

#include <cstdint>
#include <vector>

namespace sweepglass {

// Mean squared unnormalized Hann DFT magnitude at bins 0..fft/2. Observe
// complete one-sided Spectrum::analyze amplitude frames, including silence.
class NoiseProfile {
public:
    NoiseProfile(unsigned fft, unsigned window);
    void observe(const std::vector<double>& amplitudes);
    std::uint64_t frames() const { return frames_; }
    std::vector<double> raw_power() const;  // At least one frame is required.

private:
    struct Bin { long double sum = 0, correction = 0; };
    unsigned half_;
    double scale_;
    std::uint64_t frames_ = 0;
    std::vector<Bin> bins_;
};

// Return a linear amplitude gain after subtracting factor * noise in power.
// A zero noise estimate or zero factor leaves the input unchanged.
double noise_gain(double power, double noise, double factor, double minimum);

}  // namespace sweepglass
