#pragma once

#include "coherence.hpp"
#include "psd.hpp"
#include "spectrum.hpp"

#include <complex>
#include <cstdint>
#include <optional>
#include <vector>

namespace sweepglass {

struct ComparisonBin {
    double reference_psd, input_psd, difference_psd;  // One-sided power per Hz.
    std::optional<double> change_db, coherence, phase_deg;
};

// Compare synchronous, equally sampled frames. Both change and phase use
// the reference as the baseline. Difference power retains phase cancellation.
class Comparison {
public:
    Comparison(unsigned fft, unsigned rate, unsigned first, unsigned last, unsigned window);
    // Supply the full coherent-gain-normalized Spectrum of input_samples.
    // Both sample vectors hold the same number of unwindowed samples.
    void observe(const std::vector<std::complex<double>>& input_coefficients,
                 const std::vector<double>& input_samples,
                 const std::vector<double>& reference_samples);
    ComparisonBin at(unsigned k) const;
    std::uint64_t frames() const { return pair_.frames(); }

private:
    Coherence pair_;
    Welch residual_;
    Spectrum spectrum_;
    std::vector<std::complex<double>> reference_;
    std::vector<double> difference_;
};

}  // namespace sweepglass
