#include "pcm32.hpp"

#include <algorithm>
#include <cmath>
#include <cstring>
#include <limits>
#include <stdexcept>

namespace sweepglass {
namespace {

constexpr double pcm_scale = 2147483648.0;

void validate_samples(const double* samples, std::size_t count) {
    if (count > std::numeric_limits<std::size_t>::max() / std::max(sizeof(double), std::size_t{4})) {
        throw std::length_error("PCM32 buffer size overflow");
    }
    // Reject invalid blocks before touching the caller's output buffer.
    for (std::size_t i = 0; i < count; ++i) {
        if (!(samples[i] >= -1.0 && samples[i] <= 1.0)) {
            throw std::invalid_argument("PCM32 sample outside normalized range");
        }
    }
}

std::int32_t pcm_word(double sample) {
    // round() resolves ties away from zero. Saturate before converting
    // because values just below +1 can also round up to 2^31.
    const double rounded = std::round(sample * pcm_scale);
    return static_cast<std::int32_t>(std::min(rounded, pcm_scale - 1));
}

}  // namespace

AudioPlan plan_audio(std::uint64_t samples, unsigned rate, unsigned channels, std::uint64_t trailing_bytes) {
    return plan_wave(WaveEncoding::pcm32, samples, rate, channels, trailing_bytes);
}

std::vector<unsigned char> pcm32_header(std::uint64_t samples, unsigned rate, unsigned channels,
                                        std::uint64_t trailing_bytes, bool keep_rf64) {
    return wave_header(WaveEncoding::pcm32, samples, rate, channels, trailing_bytes, keep_rf64);
}

void encode_pcm32(const double* samples, std::size_t count, unsigned char* target) {
    if (count && (!samples || !target)) throw std::invalid_argument("missing PCM32 buffer");
    validate_samples(samples, count);
    for (std::size_t i = 0; i < count; ++i) {
        put_little<4>(target + 4 * i, static_cast<std::uint32_t>(pcm_word(samples[i])));
    }
}

std::uint64_t residual_pcm32(const double* original, const double* kept,
                             double* output, std::size_t count) {
    if (count && (!original || !kept || !output)) throw std::invalid_argument("missing PCM32 buffer");
    validate_samples(original, count);
    validate_samples(kept, count);

    constexpr std::int64_t low = std::numeric_limits<std::int32_t>::min();
    constexpr std::int64_t high = std::numeric_limits<std::int32_t>::max();
    std::uint64_t clipped = 0;
    for (std::size_t i = 0; i < count; ++i) {
        // Widen before subtracting. In the absence of clipping, the two
        // stored tracks sum exactly to the original quantized PCM32 word.
        const auto difference = std::int64_t{pcm_word(original[i])} - pcm_word(kept[i]);
        const auto word = std::clamp(difference, low, high);
        if (word != difference) ++clipped;
        output[i] = static_cast<double>(word) / pcm_scale;
    }
    return clipped;
}

}  // namespace sweepglass
