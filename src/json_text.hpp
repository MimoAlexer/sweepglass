#pragma once

#include <string>
#include <string_view>

namespace sweepglass {

// Return one quoted JSON string. Each malformed source byte becomes one
// U+FFFD. Escaped line separators keep diagnostics on a single line.
std::string json_string(std::string_view bytes);
bool valid_utf8(std::string_view bytes);
// Lossless, lowercase representation of the original bytes, without quotes.
std::string hex_bytes(std::string_view bytes);

}  // namespace sweepglass
