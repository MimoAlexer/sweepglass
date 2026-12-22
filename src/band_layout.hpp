#pragma once

#include "bands.hpp"

#include <cstddef>
#include <vector>

namespace sweepglass {

struct BandSlot {
    double center, width;
    bool tick;
};

// Geometry for occupied fractional octave rows. Missing indices keep their
// horizontal space. DC, when present, occupies a separate labeled position.
class BandLayout {
public:
    BandLayout(const std::vector<BandSummary>& rows, unsigned divisions);
    BandSlot at(std::size_t i) const { return slots_.at(i); }
    static double y(double power, double floor_db, double ceiling_db = 0);

private:
    std::vector<BandSlot> slots_;
};

}  // namespace sweepglass
