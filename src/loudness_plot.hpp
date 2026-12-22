#pragma once

#include "loudness_trace.hpp"
#include "output.hpp"

#include <string>

namespace sweepglass {

void write_loudness_plot(Output& file, const LoudnessTrace& trace, const LoudnessStats& stats,
                         std::uint64_t start, std::uint64_t samples, unsigned rate,
                         const std::string& signal);

}  // namespace sweepglass
