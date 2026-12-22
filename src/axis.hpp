#pragma once

#include <vector>

namespace sweepglass {

struct BinSpan {
    unsigned first, last;
};

// Frequency geometry shared by the raster and its optional SVG axes.
// Row zero is at the bottom. Bin numbers remain absolute.
class FrequencyAxis {
public:
    FrequencyAxis(unsigned first, unsigned last, unsigned max_height, bool logarithmic);
    unsigned first() const { return first_; }
    unsigned bins() const { return last_ - first_ + 1; }
    unsigned height() const { return static_cast<unsigned>(rows_.size()); }
    BinSpan row(unsigned index) const { return rows_[index]; }
    double position(double bin) const;
    std::vector<unsigned> ticks() const;
private:
    unsigned first_, last_;
    bool logarithmic_;
    double log_span_ = 0;
    std::vector<BinSpan> rows_;
};

}  // namespace sweepglass
