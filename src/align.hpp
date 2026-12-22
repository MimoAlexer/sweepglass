#pragma once

#include <cstddef>
#include <cstdint>
#include <vector>

namespace sweepglass {

// Construct one aligner per selected region. Positive lag pairs L[t] with
// R[t + lag]. Negative lag pairs L[t - lag] with R[t]. No padding or flush.
class StereoAligner {
public:
    StereoAligner(int lag, bool invert_right);

    // Consume up to 65536 input frames. Returns interleaved L,R pairs in
    // storage reused by the next push. Empty blocks preserve timing state.
    const std::vector<double>& push(const double* left, const double* right, std::size_t count);

    // Emitted -1 right samples inverted to +1 for saturation by PCM32 encoding.
    std::uint64_t clipped() const { return clipped_; }

private:
    bool hold_left_, invert_right_;
    std::vector<double> history_, output_;
    std::size_t filled_ = 0, oldest_ = 0;
    std::uint64_t clipped_ = 0;
};

}  // namespace sweepglass
