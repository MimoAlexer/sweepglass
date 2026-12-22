#pragma once

#include <cstddef>
#include <cstdint>
#include <vector>

namespace sweepglass {

// Join each frame's Mel powers and MFCCs to its delayed regression outputs.
// Call add before MfccDelta::add, then assemble from its callback, including
// the callbacks during finish. The next assemble overwrites the returned row.
class FeatureRows {
public:
    FeatureRows(unsigned bands, unsigned coefficients, unsigned radius);
    void add(const std::vector<long double>& powers, const std::vector<double>& coefficients);
    const std::vector<double>& assemble(std::uint64_t frame, const std::vector<double>& delta,
                                        const std::vector<double>& acceleration);

private:
    std::size_t offset(std::uint64_t frame) const;
    unsigned bands_, count_, capacity_;
    std::uint64_t received_ = 0, emitted_ = 0;
    std::vector<double> pending_, row_;
};

}  // namespace sweepglass
