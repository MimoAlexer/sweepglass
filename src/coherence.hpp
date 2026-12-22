#pragma once

#include <complex>
#include <cstdint>
#include <cstddef>
#include <optional>
#include <vector>

namespace sweepglass {

struct CoherenceBin {
    double left_psd, right_psd, cross_real, cross_imag;  // One-sided densities per Hz.
    std::optional<double> coherence, phase_deg;  // Squared coherence and right-minus-left phase.
};

// Each update consumes two full one-sided complex Hann spectra, using the
// same coherent-gain normalization as the corresponding linear amplitudes.
// Only the selected bins and two whole-spectrum references are retained.
class Coherence {
public:
    Coherence(unsigned fft, unsigned rate, unsigned first, unsigned last, unsigned window = 0);
    void update(const std::vector<std::complex<double>>& left,
                const std::vector<std::complex<double>>& right);
    CoherenceBin at(unsigned k) const;
    std::uint64_t frames() const { return frames_; }

private:
    struct Sum {
        long double total = 0, correction = 0;
        void add(long double x);
        long double value() const { return total + correction; }
    };
    struct Bin {
        Sum left, right, real, imag;
    };
    unsigned half_, first_, last_;
    double bin_hz_;
    long double padding_;
    std::uint64_t frames_ = 0;
    Sum left_reference_, right_reference_;
    std::vector<Bin> bins_;
};

}  // namespace sweepglass
