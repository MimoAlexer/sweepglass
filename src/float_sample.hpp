#pragma once

#include <cstdint>
#include <cstring>
#include <limits>

namespace sweepglass::float_sample {
namespace detail {

static_assert(sizeof(float) == 4 && sizeof(double) == 8 &&
              sizeof(std::uint32_t) == 4 && sizeof(std::uint64_t) == 8 &&
              std::numeric_limits<float>::is_iec559 && std::numeric_limits<float>::digits == 24 &&
              std::numeric_limits<double>::is_iec559 && std::numeric_limits<double>::digits == 53,
              "IEEE WAV decoding requires binary32 and binary64");

// Assemble the integer in native byte order without alignment assumptions.
inline std::uint32_t word32(const unsigned char* p) noexcept {
    return std::uint32_t{p[0]} | (std::uint32_t{p[1]} << 8) |
           (std::uint32_t{p[2]} << 16) | (std::uint32_t{p[3]} << 24);
}

inline std::uint64_t word64(const unsigned char* p) noexcept {
    return word32(p) | (std::uint64_t{word32(p + 4)} << 32);
}

}  // namespace detail

// With the sign removed, all encodings above +1 (including infinities and
// both NaN classes) compare larger as integers. Never evaluate a NaN here.
inline bool valid(const unsigned char* p, unsigned bytes) noexcept {
    if (!p) return false;
    if (bytes == 4) return (detail::word32(p) & 0x7fffffffu) <= 0x3f800000u;
    return bytes == 8 && (detail::word64(p) & 0x7fffffffffffffffULL) <= 0x3ff0000000000000ULL;
}

// Precondition: valid(p, bytes). Widen binary32 exactly and preserve the
// complete binary64 representation, including signed zeros and subnormals.
inline double decode(const unsigned char* p, unsigned bytes) noexcept {
    if (bytes == 4) {
        const auto bits = detail::word32(p);
        float value;
        std::memcpy(&value, &bits, sizeof value);
        return value;
    }
    const auto bits = detail::word64(p);
    double value;
    std::memcpy(&value, &bits, sizeof value);
    return value;
}

}  // namespace sweepglass::float_sample
