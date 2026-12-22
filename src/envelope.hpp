#pragma once

#include <cstddef>
#include <cstdint>
#include <vector>

namespace sweepglass {

struct EnvelopeBin {
    // Selection-relative [start, end), including the first occurrence of each extremum.
    std::uint64_t start, end, minimum_index, maximum_index;
    double minimum, maximum, dc_offset, rms;
};

// Feed each unwindowed sample once, in order. The result is owned by the
// reducer. A premature finish() leaves the current column intact.
class Envelope {
public:
    Envelope(std::uint64_t samples, unsigned columns);
    void add(double sample);
    const std::vector<EnvelopeBin>& finish();

private:
    struct Sum {
        long double total = 0, correction = 0;
        void add(long double value);
        long double value() const { return total + correction; }
    };
    std::vector<EnvelopeBin> bins_;
    std::size_t column_ = 0;
    std::uint64_t next_ = 0;
    Sum signal_, energy_;
};

}  // namespace sweepglass
