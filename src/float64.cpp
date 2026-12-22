#include "float64.hpp"

#include <algorithm>
#include <cstring>
#include <limits>
#include <stdexcept>

namespace sweepglass {
namespace {

std::uint64_t bits(const double* sample) {
    static_assert(sizeof(double) == 8 && sizeof(std::uint64_t) == 8 &&
                  std::numeric_limits<double>::is_iec559 && std::numeric_limits<double>::digits == 53,
                  "IEEE WAV export requires binary64");
    std::uint64_t word;
    std::memcpy(&word, sample, sizeof word);
    return word;
}

}  // namespace

AudioPlan plan_float64(std::uint64_t samples, unsigned rate, unsigned channels,
                       std::uint64_t trailing_bytes) {
    return plan_wave(WaveEncoding::float64, samples, rate, channels, trailing_bytes);
}

std::vector<unsigned char> float64_header(std::uint64_t samples, unsigned rate, unsigned channels,
                                          std::uint64_t trailing_bytes, bool keep_rf64) {
    return wave_header(WaveEncoding::float64, samples, rate, channels, trailing_bytes, keep_rf64);
}

void encode_float64(const double* samples, std::size_t count, unsigned char* target) {
    if (count && (!samples || !target)) throw std::invalid_argument("missing float64 buffer");
    if (count > std::numeric_limits<std::size_t>::max() / 8) {
        throw std::length_error("float64 buffer size overflow");
    }
    // Inspect magnitude bits before writing any output. This rejects every
    // NaN without evaluating it, including signaling NaNs.
    for (std::size_t i = 0; i < count; ++i) {
        if ((bits(samples + i) & 0x7fffffffffffffffULL) > 0x3ff0000000000000ULL) {
            throw std::invalid_argument("float64 sample outside normalized range");
        }
    }
    for (std::size_t i = 0; i < count; ++i) put_little<8>(target + 8 * i, bits(samples + i));
}

}  // namespace sweepglass
