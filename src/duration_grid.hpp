#pragma once

#include <cstdint>
#include <optional>

namespace sweepglass {

// Round a duration to the nearest even window length or integer hop.
// Halfway values round upward. Check bounds after rounding, never clamp.
std::optional<unsigned> rounded_samples(std::uint64_t ns, unsigned rate, bool even);

// Smallest radix-2 transform that fits a supported even analysis window.
unsigned automatic_fft(unsigned window);

}  // namespace sweepglass
