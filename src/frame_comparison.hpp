#pragma once

#include <cstddef>
#include <optional>
#include <vector>

namespace sweepglass {

struct FrameComparison {
    double reference_rms, input_rms, difference_rms, difference_peak;
    std::size_t peak_offset;  // First absolute error peak in this frame.
    std::optional<double> level_change_db, signal_error_db, correlation;
};

// Unwindowed paired samples in [-1,1]. RMS includes DC. Difference is
// input minus reference with no clipping. Ignore any trailing padding.
// Empty frames return zero levels, offset zero and no ratios.
FrameComparison compare_frame(const std::vector<double>& reference,
                              const std::vector<double>& input, std::size_t valid);

}  // namespace sweepglass
