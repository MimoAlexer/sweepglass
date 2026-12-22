#pragma once

#include <cstddef>
#include <stdexcept>

namespace sweepglass {

inline bool supported_length(std::size_t n) {
    return n >= 16 && n <= 65536 && (n & (n - 1)) == 0;
}

// Even M keeps the Hann center and timestamps on exact samples.
// Only the zero-padded transform needs a radix-2 length.
inline bool supported_window(std::size_t n) {
    return n >= 16 && n <= 65536 && n % 2 == 0;
}

// For a spectrum, this is the smallest transform that holds the window.
// For linear correlation, use twice this transform to avoid wraparound.
inline std::size_t covering_transform(std::size_t window) {
    if (!supported_window(window)) throw std::invalid_argument("invalid transform window");
    std::size_t length = 16;
    while (length < window) length *= 2;
    return length;
}

// M real samples receive a periodic Hann, then N-M zeros complete the FFT.
// A zero window argument is the native API's default, M = N.
inline std::size_t hann_length(std::size_t fft, std::size_t window) {
    if (!window) window = fft;
    if (!supported_length(fft) || !supported_window(window) || window > fft) {
        throw std::invalid_argument("expected an even window and power-of-two FFT, 16 <= window <= FFT <= 65536");
    }
    return window;
}

inline long double padding_factor(std::size_t fft, std::size_t window) {
    return static_cast<long double>(fft) / hann_length(fft, window);
}

}  // namespace sweepglass
