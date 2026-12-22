#pragma once

#include "reassign.hpp"

#include <algorithm>
#include <cstddef>

namespace sweepglass {

// A view into reusable transform buffers. No coordinates survive the next
// frame. Bounds are physical (real samples and Nyquist), independent of crop.
class ReassignedFrame {
public:
    ReassignedFrame(const std::vector<Reassigned>& points, const std::vector<double>& amplitudes,
                    double minimum, unsigned rate, std::size_t valid_samples)
        : points_(points), amplitudes_(amplitudes), minimum_(minimum), rate_(rate),
          valid_(static_cast<double>(valid_samples)) {}

    Reassigned at(std::size_t k) const {
        auto point = points_.at(k);
        if (!point.valid || amplitudes_.at(k) < minimum_ || point.sample_offset < 0 ||
            point.sample_offset >= valid_) return {};
        // Allow only rounding-sized excursions at DC and Nyquist.
        const double edge = rate_ / 2.0;
        const double tolerance = 1e-10 * rate_;
        if (point.frequency_hz < -tolerance || point.frequency_hz > edge + tolerance) return {};
        point.frequency_hz = std::clamp(point.frequency_hz, 0.0, edge);
        return point;
    }

private:
    const std::vector<Reassigned>& points_;
    const std::vector<double>& amplitudes_;
    double minimum_;
    unsigned rate_;
    double valid_;
};

}  // namespace sweepglass
