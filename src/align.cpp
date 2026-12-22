#include "align.hpp"

#include <algorithm>
#include <limits>
#include <stdexcept>

namespace sweepglass {

StereoAligner::StereoAligner(int lag, bool invert_right)
    : hold_left_(lag > 0), invert_right_(invert_right) {
    if (lag < -32768 || lag > 32768) throw std::invalid_argument("stereo lag outside +/-32768");
    history_.resize(static_cast<std::size_t>(lag < 0 ? -lag : lag));
}

const std::vector<double>& StereoAligner::push(const double* left, const double* right,
                                               std::size_t count) {
    if (count > 65536 || (count && (!left || !right))) {
        throw std::invalid_argument("invalid stereo alignment block");
    }
    // The earlier channel supplies the history. The other channel's first
    // |lag| samples have no counterpart inside this selection.
    const auto warmup = std::min(count, history_.size() - filled_);
    output_.reserve(2 * (count - warmup));
    output_.clear();
    if (warmup) {
        std::copy_n(hold_left_ ? left : right, warmup, history_.data() + filled_);
        filled_ += warmup;
    }

    for (std::size_t i = warmup; i < count; ++i) {
        double l = left[i], r = right[i];
        if (!history_.empty()) {
            // Emit the oldest held sample and replace it with the current input.
            std::swap(history_[oldest_], hold_left_ ? l : r);
            if (++oldest_ == history_.size()) oldest_ = 0;
        }
        if (invert_right_) {
            // Count after alignment so a discarded prefix or suffix cannot
            // contribute. Leave the actual saturation to the PCM encoder.
            if (r == -1.0) {
                if (clipped_ == std::numeric_limits<std::uint64_t>::max()) {
                    throw std::overflow_error("alignment clipping counter exhausted");
                }
                ++clipped_;
            }
            r = -r;
        }
        output_.push_back(l);
        output_.push_back(r);
    }
    return output_;
}

}  // namespace sweepglass
