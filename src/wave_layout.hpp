#pragma once

#include "little_endian.hpp"

#include <cstdint>
#include <vector>

namespace sweepglass {

struct AudioPlan {
    bool fits, rf64;
    std::uint64_t data_bytes, file_bytes;
};

enum class WaveEncoding { pcm32, float64 };

constexpr unsigned sample_bytes(WaveEncoding encoding) {
    return encoding == WaveEncoding::float64 ? 8u : 4u;
}

// Header sizing, RF64 thresholds and the ds64 fields use one shared plan.
// Counts are sample frames. Trailing bytes include chunk headers and padding.
// Nonzero speaker masks select extensible binary64 and specify one bit per
// channel. A zero mask retains the ordinary mono/stereo layout.
AudioPlan plan_wave(WaveEncoding encoding, std::uint64_t samples, unsigned rate,
                    unsigned channels, std::uint64_t trailing_bytes,
                    std::uint32_t channel_mask = 0);
std::vector<unsigned char> wave_header(WaveEncoding encoding, std::uint64_t samples,
                                       unsigned rate, unsigned channels,
                                       std::uint64_t trailing_bytes, bool keep_rf64,
                                       std::uint32_t channel_mask = 0);

}  // namespace sweepglass
