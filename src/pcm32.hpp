#pragma once

#include "wave_layout.hpp"

#include <cstddef>
#include <cstdint>
#include <vector>

namespace sweepglass {

// Mono or stereo signed PCM32. Counts are per channel. An unsupported count or rate yields an all-zero plan.
// Trailing bytes include chunk headers and any padding, separate from PCM data.
AudioPlan plan_audio(std::uint64_t samples, unsigned rate, unsigned channels = 1,
                     std::uint64_t trailing_bytes = 0);
std::vector<unsigned char> pcm32_header(std::uint64_t samples, unsigned rate,
                                        unsigned channels = 1, std::uint64_t trailing_bytes = 0,
                                        bool keep_rf64 = false);

// Write exactly count * 4 little-endian bytes into caller-owned storage.
// The input and output buffers must be disjoint. Zero count needs no buffers.
void encode_pcm32(const double* samples, std::size_t count, unsigned char* target);

// Subtract quantized kept words from quantized original words, then saturate
// the differences to signed PCM32. Return the number of clipped differences.
// Output may equal either input or be disjoint. Zero count needs no buffers.
std::uint64_t residual_pcm32(const double* original, const double* kept,
                             double* output, std::size_t count);

}  // namespace sweepglass
