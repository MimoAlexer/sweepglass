#include "onsets.hpp"

#include <cmath>
#include <limits>
#include <stdexcept>

namespace sweepglass {

OnsetPicker::OnsetPicker(double threshold_db, unsigned radius)
    : threshold_(threshold_db), radius_(radius) {
    if (!(threshold_db >= -240 && threshold_db <= 0) || radius > 4096) {
        throw std::invalid_argument("invalid onset threshold or radius");
    }
    recent_.resize(radius + 1);
}

OnsetPicker::Neighbor& OnsetPicker::neighbor(std::size_t offset) {
    const auto i = head_ + offset;
    return recent_[i < recent_.size() ? i : i - recent_.size()];
}

std::optional<Onset> OnsetPicker::update(const Flux& flux) {
    if (finished_) throw std::logic_error("onset picker already finished");
    if (!std::isfinite(flux.rise) || !std::isfinite(flux.fall) || flux.rise < 0 || flux.fall < 0) {
        throw std::invalid_argument("onset flux must be finite and nonnegative");
    }
    if (frame_ == std::numeric_limits<std::uint64_t>::max()) {
        throw std::overflow_error("onset frame counter exhausted");
    }
    ++frame_;
    // Decreasing deque of rises in the left neighborhood. A strictly larger
    // rise shadows a smaller one until the latter expires. Equal rises stay
    // in arrival order so a plateau cannot create a later local maximum.
    while (count_ && frame_ - recent_[head_].frame > radius_) {
        if (++head_ == recent_.size()) head_ = 0;
        --count_;
    }
    if (flux.rise > 0) {
        while (count_ && neighbor(count_ - 1).rise < flux.rise) --count_;
        // A pending winner dominates all observations since its left edge.
        // Only a new strict maximum can displace it in the next radius frames.
        if (!count_) pending_ = Onset{frame_, flux};
        neighbor(count_) = {frame_, flux.rise};
        ++count_;
    }
    if (pending_ && frame_ - pending_->frame == radius_) return take();
    return std::nullopt;
}

std::optional<Onset> OnsetPicker::take() {
    const auto result = pending_;
    pending_.reset();
    // Compare the reported dB value directly to preserve inclusive thresholds.
    if (result && 20 * std::log10(result->flux.rise) >= threshold_) return result;
    return std::nullopt;
}

std::optional<Onset> OnsetPicker::finish() {
    finished_ = true;
    // Two winners must be farther than radius apart. At most one remains
    // in the final radius frames, where the right neighborhood ends at EOF.
    return take();
}

}  // namespace sweepglass
