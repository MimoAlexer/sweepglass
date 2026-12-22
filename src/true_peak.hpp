#pragma once

#include <array>
#include <cstddef>
#include <cstdint>

namespace sweepglass {

struct TruePeakStats {
    std::uint64_t samples, sample_peak_index, true_peak_index;
    unsigned quarter;  // Estimated peak time is true_peak_index + quarter / 4.
    double sample_peak, true_peak;
};

// Process one continuous selection. Absolute peaks are compared in time
// order, with exact original values at every integer sample position.
class TruePeakMeter {
public:
    void add(double input);
    TruePeakStats finalize();

private:
    void append(double input);
    void consider(double value, unsigned quarter);

    TruePeakStats stats_{};
    std::array<double, 64> ring_{};  // Mirrored for contiguous 32-tap reads.
    std::size_t head_ = 0;
    std::uint64_t interval_ = 0;
    unsigned warmup_ = 16;
    bool finished_ = false;
};

}  // namespace sweepglass
