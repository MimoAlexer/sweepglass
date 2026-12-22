#include "mfcc_delta.hpp"

#include <algorithm>
#include <cmath>
#include <limits>
#include <stdexcept>
#include <utility>

namespace sweepglass {

MfccDelta::MfccDelta(unsigned count, unsigned radius, Sink output)
    : count_(count), radius_(radius), output_(std::move(output)) {
    if (!count || count > 256 || !radius || radius > 16 || !output_) {
        throw std::invalid_argument("invalid MFCC delta dimensions or output");
    }
    denominator_ = radius * (radius + 1) * (2 * radius + 1) / 3;  // 2 sum(n^2)
    const auto capacity = (2 * radius + 1) * count;
    coefficients_.resize(capacity);
    differences_.resize(capacity);
    delta_.resize(count);
    acceleration_.resize(count);
    sums_.resize(count);
}

std::size_t MfccDelta::offset(std::uint64_t frame) const {
    return static_cast<std::size_t>(frame % (2 * radius_ + 1)) * count_;
}

void MfccDelta::regress(const std::vector<double>& ring, std::uint64_t length,
                        std::uint64_t frame, double* destination) {
    std::fill(sums_.begin(), sums_.end(), 0.0L);
    for (unsigned n = 1; n <= radius_; ++n) {
        const auto left = frame < n ? 0 : frame - n;
        const auto right = frame + std::min<std::uint64_t>(n, length - 1 - frame);
        const auto* earlier = ring.data() + offset(left);
        const auto* later = ring.data() + offset(right);
        for (unsigned i = 0; i < count_; ++i) {
            sums_[i] += n * (static_cast<long double>(later[i]) - earlier[i]);
        }
    }
    for (unsigned i = 0; i < count_; ++i) {
        destination[i] = static_cast<double>(sums_[i] / denominator_);
    }
}

void MfccDelta::add(const std::vector<double>& coefficients) {
    if (closed_) throw std::logic_error("closed MFCC delta stream");
    if (frames_ == std::numeric_limits<std::uint64_t>::max()) {
        throw std::overflow_error("MFCC frame count overflow");
    }
    if (coefficients.size() != count_) throw std::invalid_argument("wrong MFCC coefficient count");
    for (double x : coefficients) {
        if (!std::isfinite(x)) throw std::invalid_argument("non-finite MFCC coefficient");
    }
    std::copy(coefficients.begin(), coefficients.end(), coefficients_.data() + offset(frames_));
    ++frames_;
    if (frames_ - computed_ > radius_) advance();
}

void MfccDelta::advance() {
    regress(coefficients_, frames_, computed_, differences_.data() + offset(computed_));
    ++computed_;
    if (computed_ - emitted_ > radius_) emit();
}

void MfccDelta::emit() {
    std::copy_n(differences_.data() + offset(emitted_), count_, delta_.data());
    regress(differences_, computed_, emitted_, acceleration_.data());
    // Reject reentrancy and prevent retrying a partially written frame.
    closed_ = true;
    output_(emitted_, delta_, acceleration_);
    ++emitted_;
    closed_ = false;
}

void MfccDelta::finish() {
    if (closed_) throw std::logic_error("closed MFCC delta stream");
    // Complete exactly one delta per real frame. Acceleration then replicates
    // the final real delta, never a delta computed on artificial extra frames.
    while (computed_ < frames_) advance();
    while (emitted_ < computed_) emit();
    closed_ = true;
}

}  // namespace sweepglass
