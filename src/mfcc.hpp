#pragma once

#include <vector>

namespace sweepglass {

// Orthonormal DCT-II of the natural logarithm of floored Mel powers.
// The first coefficient is c0. The next call overwrites the result.
class Mfcc {
public:
    Mfcc(unsigned bands, unsigned count, double floor_db);
    const std::vector<double>& analyze(const std::vector<long double>& powers);

private:
    long double floor_, log_floor_, root_;
    std::vector<long double> basis_, centered_;
    std::vector<double> output_;
};

}  // namespace sweepglass
