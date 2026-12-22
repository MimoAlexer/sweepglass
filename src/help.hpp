#pragma once

#include <string>
#include <string_view>

namespace sweepglass {

void print_help(std::string_view topic = {});
void find_options(std::string_view query);
std::string option_hint(std::string_view key);

}  // namespace sweepglass
