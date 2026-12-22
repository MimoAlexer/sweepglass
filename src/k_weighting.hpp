#pragma once

namespace sweepglass {

// Mono K-weighting, initially at rest. Keep one filter per continuous
// channel, carrying state across all read blocks. Output may exceed unity.
class KWeighting {
public:
    explicit KWeighting(unsigned rate);
    double filter(double input);

private:
    long double b0_, b1_, b2_, a1_, a2_;
    long double hp_a2_, hp_sum_;
    long double previous_ = 0, shelf_1_ = 0, shelf_2_ = 0, last_shelf_ = 0;
    long double output_ = 0, step_ = 0;
};

}  // namespace sweepglass
