#pragma once

#include <complex>
#include <cstddef>
#include <optional>
#include <vector>

namespace sweepglass {

struct Pitch {
    double hz;
    double clarity;  // Interpolated NSDF peak in [0,1], not a probability.
};

// Monophonic periodicity on one full, unwindowed frame. Space and plan are
// reused across calls. A size-N frame covers periods of 4 to N/2 samples.
class PitchDetector {
public:
    PitchDetector(std::size_t size, unsigned rate, double low_hz, double high_hz,
                  double threshold);
    std::optional<Pitch> analyze(const std::vector<double>& samples);

private:
    std::size_t size_;
    double rate_, low_hz_, high_hz_, threshold_;
    std::vector<std::complex<double>> roots_, work_;
    std::vector<long double> energy_;
    std::vector<double> nsdf_;
    std::vector<Pitch> peaks_;

    void autocorrelate();
    Pitch interpolate(std::size_t lag, double angle, double sine) const;
};

}  // namespace sweepglass
