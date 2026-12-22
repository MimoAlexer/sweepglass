#include "noise_robust.hpp"

#include <algorithm>
#include <array>
#include <limits>
#include <stdexcept>
#include <utility>

namespace sweepglass {

unsigned RobustNoise::blocks(std::uint64_t frames) {
    return static_cast<unsigned>(std::min<std::uint64_t>(frames, limit));
}

RobustNoise::RobustNoise(unsigned fft, unsigned window, std::uint64_t frames)
    : fft_(fft), window_(window), groups_(blocks(frames)),
      current_(std::in_place, fft, window) {
    if (!groups_) throw std::invalid_argument("robust noise requires a positive frame count");
    base_ = frames / groups_;
    extra_ = static_cast<unsigned>(frames % groups_);
    means_.reserve(groups_);
}

void RobustNoise::observe(const std::vector<double>& amplitudes) {
    if (!current_) throw std::logic_error("too many frames for robust noise estimate");
    current_->observe(amplitudes);
    // No cumulative boundary multiplication, even for UINT64_MAX frames.
    const auto target = base_ + (means_.size() < extra_ ? 1 : 0);
    if (current_->frames() == target) {
        means_.push_back(current_->raw_power());
        if (means_.size() < groups_) current_.emplace(fft_, window_);
        else current_.reset();
    }
}

std::vector<double> RobustNoise::raw_power() const {
    if (means_.size() != groups_) throw std::logic_error("incomplete robust noise estimate");
    std::vector<double> result(means_.front().size());
    std::array<double, limit> column{};
    const auto middle = groups_ / 2;
    for (std::size_t k = 0; k < result.size(); ++k) {
        for (unsigned j = 0; j < groups_; ++j) column[j] = means_[j][k];
        std::sort(column.begin(), column.begin() + groups_);
        const double upper = column[middle];
        if (groups_ % 2) {
            result[k] = upper;
        } else {
            const double lower = column[middle - 1];
            // Preserve tiny powers and avoid overflowing the two-term sum.
            result[k] = upper <= std::numeric_limits<double>::max() / 2
                      ? (lower + upper) / 2 : lower / 2 + upper / 2;
        }
    }
    return result;
}

}  // namespace sweepglass
