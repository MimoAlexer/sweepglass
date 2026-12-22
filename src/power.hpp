#pragma once

#include <cstddef>

namespace sweepglass {

// For coherent-gain-corrected Hann amplitudes, divide this one-sided
// weight by three and the zero-padding factor N/M for mean square.
// DC and Nyquist have no mirror bin.
inline long double hann_weight(double amplitude, std::size_t bin, std::size_t half) {
    const long double a = amplitude;
    return (bin == 0 || bin == half ? 2.0L : 1.0L) * a * a;
}

}  // namespace sweepglass
