#pragma once

#include <complex>
#include <cstddef>
#include <cstdint>
#include <vector>

namespace sweepglass {

// The constructor copies the needed bin values. A null power vector disables
// subtraction. This leaves the original all-pass and band-only paths intact.
struct NoiseReduction {
    const std::vector<double>* power = nullptr;
    double factor = 1, minimum = 0;
};

// Windowed contribution to weighted overlap-add. Bin endpoints are inclusive.
// Sum apply() outputs and weights() over the same offsets before dividing.
// The returned output buffer is reused on the next call.
class BandFrame {
public:
    BandFrame(std::size_t fft, unsigned first, unsigned last, std::size_t window = 0,
              NoiseReduction reduction = {});
    const std::vector<double>& apply(const std::vector<double>& input);
    const std::vector<double>& weights() const { return weights_; }

private:
    std::vector<double> window_, weights_, output_;
    std::vector<std::complex<double>> roots_, work_;
    std::vector<std::uint16_t> muted_;
    struct NoiseBin {
        std::uint16_t positive, negative;
        double reference;
    };
    std::vector<NoiseBin> noise_;
    double factor_ = 0, minimum_ = 1;
};

}  // namespace sweepglass
