#pragma once

#include "audio_clip.hpp"
#include "gain_plan.hpp"
#include "output.hpp"
#include "routing.hpp"

#include <optional>

namespace sweepglass {

class DetectedCues;

struct NormalizedLevels {
    unsigned channels;
    std::uint32_t channel_mask;
    std::optional<double> integrated_lufs;
    double true_peak_dbtp;
};

// Reread the same open input after the original measurements are complete.
// The output inherits the selection's timeline and marker policy.
NormalizedLevels write_normalized(Output& output, WaveReader& reader, const AudioClip& clip,
                                  const Routing& routes, bool program, const GainPlan& gain,
                                  const DetectedCues* cues);

}  // namespace sweepglass
