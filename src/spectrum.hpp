#pragma once

#include <complex>
#include <cstddef>
#include <vector>

namespace sweepglass {

double dbfs(double amplitude);
// Smallest positive binary64 amplitude meeting the inclusive dBFS threshold.
double floor_amplitude(double floor_db);

struct Peak {
    std::size_t bin;
    double amplitude;
};

// Reusable single-frame transform. All scratch space is allocated at construction.
class Spectrum {
public:
    explicit Spectrum(std::size_t size, std::size_t window = 0);

    // The returned one-sided linear amplitudes are overwritten on the next call.
    // Optionally retain complex coefficients from this same transform.
    const std::vector<double>& analyze(const std::vector<double>& samples,
                                       std::vector<std::complex<double>>* values = nullptr);

    // Same one-sided scale as analyze(), retaining the complex phase.
    // The caller owns the output so a stereo pair can reuse one FFT plan.
    void coefficients(const std::vector<double>& samples, std::vector<std::complex<double>>& out);

private:
    template<typename Store>
    void transform(const std::vector<double>& samples, Store store);
    std::vector<std::size_t> reversed_;
    std::vector<std::complex<double>> roots_;
    std::vector<std::complex<double>> work_;
    std::vector<double> window_;
    std::vector<double> amplitudes_;
};

// Positive local maxima at or above minimum, in descending amplitude order.
std::vector<Peak> peaks(const std::vector<double>& amplitudes, std::size_t limit,
                        double minimum, std::size_t first_bin = 0,
                        std::size_t last_bin = static_cast<std::size_t>(-1));

}  // namespace sweepglass
