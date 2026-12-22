#pragma once

#include <array>
#include <vector>

namespace sweepglass {

inline constexpr std::array<const char*, 12> pitch_classes{
    "C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"};

// Fold positive FFT bins onto C, C#, D, ..., B. Linear interpolation in
// semitones preserves the selected mean square apart from the excluded DC.
class Chroma {
public:
    Chroma(unsigned fft, unsigned rate, unsigned first_bin, unsigned last_bin,
           unsigned window, double a4_hz);

    // Supply a full one-sided Spectrum amplitude vector.
    std::array<long double, 12> analyze(const std::vector<double>& amplitudes) const;

private:
    struct Split {
        unsigned nearest, neighbor;
        double fraction;  // Share for the more distant class, at most one half.
    };

    unsigned half_, first_, last_;
    long double divisor_;
    std::vector<Split> splits_;
};

}  // namespace sweepglass
