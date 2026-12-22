#pragma once

#include "wave_layout.hpp"

#include <cstddef>
#include <cstdint>
#include <vector>

namespace sweepglass {

// Counts are frames per channel. Trailing bytes include any metadata headers
// and padding. An unsupported sample count, channel count or rate returns {}.
AudioPlan plan_float64(std::uint64_t samples, unsigned rate, unsigned channels = 1,
                       std::uint64_t trailing_bytes = 0);
std::vector<unsigned char> float64_header(std::uint64_t samples, unsigned rate,
                                          unsigned channels = 1, std::uint64_t trailing_bytes = 0,
                                          bool keep_rf64 = false);

// Encode count interleaved, normalized samples into count * 8 little-endian
// bytes. Buffers must be disjoint. Zero count needs no buffers.
void encode_float64(const double* samples, std::size_t count, unsigned char* target);

}  // namespace sweepglass
