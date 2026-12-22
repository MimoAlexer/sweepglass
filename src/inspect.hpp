#pragma once

#include "options.hpp"
#include "routing.hpp"
#include "selection.hpp"
#include "wav.hpp"

#include <iosfwd>

namespace sweepglass {

class ComparisonSource;

// No PCM decoding, FFT allocation or output-file creation is needed for this plan.
void inspect(std::ostream& out, const Options& options, const WaveInfo& input,
             const Selection& region, const Routing& routes, const WaveInfo* reference,
             const ComparisonSource* comparison);

}  // namespace sweepglass
