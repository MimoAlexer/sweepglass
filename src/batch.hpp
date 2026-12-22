#pragma once

#include "options.hpp"
#include "output.hpp"

#include <iosfwd>

namespace sweepglass {

// The runner uses the preflighted destinations for exactly one recording.
// The third argument receives the per-file plan or summary (JSON modes only).
using AnalyzeFile = int (*)(Options options, OutputSet& outputs, std::ostream& json);

int run_batch(const Options& options, AnalyzeFile analyze);

}  // namespace sweepglass
