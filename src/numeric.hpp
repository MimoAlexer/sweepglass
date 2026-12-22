#pragma once

#include <charconv>
#include <stdexcept>
#include <string>

namespace sweepglass {

// Lossless and independent of the locale, like the CSV number encoding.
inline std::string number(double value) {
    char data[64];
    const auto result = std::to_chars(data, data + sizeof data, value);
    if (result.ec != std::errc{}) throw std::logic_error("cannot encode numeric value");
    return {data, result.ptr};
}

}  // namespace sweepglass
