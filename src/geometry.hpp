#pragma once

#include <cstdint>
#include <limits>
#include <stdexcept>
#include <string>

namespace sweepglass {

// A 64-bit recording size multiplied by a bin count may exceed 64 bits.
// Base-10 blocks keep large inspection counts exact without compiler extensions.
inline std::string count_product(std::uint64_t n, std::uint32_t factor) {
    if (factor > 1048576) throw std::logic_error("unexpected count multiplier");
    constexpr std::uint64_t base = 1000000000;
    const std::uint64_t low = n % base * factor;
    const std::uint64_t high = n / base * factor + low / base;
    auto tail = std::to_string(low % base);
    if (!high) return tail;
    return std::to_string(high) + std::string(9 - tail.size(), '0') + tail;
}

// Map the frame start or center to a display column. The fast path handles
// ordinary recordings. For enormous selections compare against exact column
// boundaries instead of overflowing frame * width.
inline unsigned plot_column(std::uint64_t frame, unsigned width, std::uint64_t frames, bool center) {
    if (frame >= frames || width == 0 || width > 1048576) {
        throw std::logic_error("invalid display column");
    }
    const auto offset = center ? width / 2 : 0;
    if (frame < std::numeric_limits<std::uint64_t>::max() / 1048576) {
        return static_cast<unsigned>((frame * width + offset) / frames);
    }
    const auto q = frames / width, r = frames % width;
    unsigned left = 0, right = width;
    while (right - left > 1) {
        const auto middle = (left + right) / 2;
        // First frame j with j*width + offset >= middle*frames.
        const auto first = middle * q + (middle * r + width - 1 - offset) / width;
        if (first <= frame) left = middle;
        else right = middle;
    }
    return left;
}

// Rounded tick coordinates preserve both endpoints, even for very large counts.
inline std::uint64_t tick_index(std::uint64_t last, unsigned i, unsigned intervals) {
    if (i > intervals) throw std::logic_error("invalid tick");
    if (!intervals) return 0;
    return i * (last / intervals) + (i * (last % intervals) + intervals / 2) / intervals;
}

}  // namespace sweepglass
