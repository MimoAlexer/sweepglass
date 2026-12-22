#pragma once

#include <optional>

namespace sweepglass {

struct GainPlan {
    double target_lufs, ceiling_dbtp;
    std::optional<double> input_peak_dbtp, requested_gain_db, peak_limit_db;
    std::optional<double> gain_db, gain_linear, estimated_lufs, estimated_peak_dbtp;
    bool peak_limited;
};

// A single constant gain for the whole selection. The estimates assume the
// same loudness gate membership and peak grid after scaling. Missing input
// loudness leaves the gain unset even if the input peak is measurable.
GainPlan plan_gain(std::optional<double> integrated_lufs, double true_peak,
                   double target_lufs, double ceiling_dbtp);

}  // namespace sweepglass
