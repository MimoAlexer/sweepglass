#pragma once

#include <cstddef>
#include <optional>
#include <vector>

namespace sweepglass {

struct StereoFeatures {
    double left_rms, right_rms, mid_rms, side_rms;
    std::optional<double> correlation;    // Pearson r, absent if either channel is constant.
    std::optional<double> side_fraction;  // Side / (mid + side) power, absent for silence.
};

// Paired, unwindowed samples. RMS and the side fraction include DC. Pearson
// correlation removes each channel's mean separately. Any padding is ignored.
StereoFeatures stereo_features(const std::vector<double>& left,
                               const std::vector<double>& right, std::size_t valid);

}  // namespace sweepglass
