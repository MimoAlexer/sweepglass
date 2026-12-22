#pragma once

#include <cmath>
#include <complex>
#include <cstddef>
#include <vector>

namespace sweepglass::complex_fft {

// Internal radix-2 pair. Callers provide power-of-two work buffers and
// precompute the first half of the corresponding unit-circle roots once.
using Buffer = std::vector<std::complex<double>>;

inline void prepare_roots(Buffer& roots) {
    const auto size = roots.size();
    const double step = -std::acos(-1.0) / static_cast<double>(size);
    for (std::size_t k = 0; k < size; ++k) {
        roots[k] = std::polar(1.0, step * static_cast<double>(k));
    }
}

// Decimation in frequency leaves the transform in bit-reversed order.
inline void forward(Buffer& work, const Buffer& roots) {
    const std::size_t length = work.size();
    for (std::size_t width = length; width > 1; width /= 2) {
        const std::size_t stride = length / width;
        for (std::size_t base = 0; base < length; base += width) {
            for (std::size_t j = 0; j < width / 2; ++j) {
                const auto a = work[base + j];
                const auto b = work[base + j + width / 2];
                work[base + j] = a + b;
                work[base + j + width / 2] = (a - b) * roots[j * stride];
            }
        }
    }
}

// Decimation in time consumes that same permutation. Callers apply the
// 1 / work.size() scale as part of their own normalization.
inline void inverse(Buffer& work, const Buffer& roots) {
    const std::size_t length = work.size();
    for (std::size_t width = 2; width <= length; width *= 2) {
        const std::size_t stride = length / width;
        for (std::size_t base = 0; base < length; base += width) {
            for (std::size_t j = 0; j < width / 2; ++j) {
                const auto a = work[base + j];
                const auto b = work[base + j + width / 2] * std::conj(roots[j * stride]);
                work[base + j] = a + b;
                work[base + j + width / 2] = a - b;
            }
        }
    }
}

}  // namespace sweepglass::complex_fft
