#pragma once

#include "meter.hpp"
#include "psd.hpp"
#include "routing.hpp"
#include "selection.hpp"

#include <string>

namespace sweepglass {

// The time-domain meter sees every selected sample once. Welch sees the
// complete one-sided grid so a cropped band edge cannot manufacture a peak.
std::string summary_json(const Options& opts, const WaveInfo& wave, const Selection& region,
                         const Routing& routes, const ChannelStats& stats, const Welch& spectrum);

}  // namespace sweepglass
