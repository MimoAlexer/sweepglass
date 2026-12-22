#include "feature_rows.hpp"

#include <algorithm>
#include <cmath>
#include <limits>
#include <stdexcept>

namespace sweepglass {
namespace {

void validate(const std::vector<double>& values, unsigned count) {
    if (values.size() != count) throw std::invalid_argument("wrong feature coefficient count");
    for (double x : values) {
        if (!std::isfinite(x)) throw std::invalid_argument("non-finite feature coefficient");
    }
}

}  // namespace

FeatureRows::FeatureRows(unsigned bands, unsigned coefficients, unsigned radius)
    : bands_(bands), count_(coefficients) {
    if (!count_ || count_ > bands_ || bands_ > 256 || !radius || radius > 16) {
        throw std::invalid_argument("invalid feature row dimensions");
    }
    // The 2R delayed prefixes and the incoming one must coexist until the
    // regression callback consumes the oldest. Keep a single complete row.
    capacity_ = 2 * radius + 1;
    pending_.resize(capacity_ * (bands_ + count_));
    row_.resize(bands_ + 3 * count_);
}

std::size_t FeatureRows::offset(std::uint64_t frame) const {
    return static_cast<std::size_t>(frame % capacity_) * (bands_ + count_);
}

void FeatureRows::add(const std::vector<long double>& powers, const std::vector<double>& coefficients) {
    if (received_ == std::numeric_limits<std::uint64_t>::max()) {
        throw std::overflow_error("feature frame count overflow");
    }
    if (received_ - emitted_ == capacity_) throw std::logic_error("too many pending feature rows");
    if (powers.size() != bands_) throw std::invalid_argument("wrong feature power count");
    validate(coefficients, count_);
    auto* destination = pending_.data() + offset(received_);
    for (long double power : powers) {
        if (!(power >= 0 && power <= std::numeric_limits<double>::max())) {
            throw std::invalid_argument("invalid feature power");
        }
        *destination++ = static_cast<double>(power);
    }
    std::copy(coefficients.begin(), coefficients.end(), destination);
    ++received_;
}

const std::vector<double>& FeatureRows::assemble(std::uint64_t frame, const std::vector<double>& delta,
                                                 const std::vector<double>& acceleration) {
    if (frame != emitted_ || frame >= received_) {
        throw std::logic_error("unavailable or out-of-order feature row");
    }
    validate(delta, count_);
    validate(acceleration, count_);
    auto* next = std::copy_n(pending_.data() + offset(frame), bands_ + count_, row_.data());
    next = std::copy(delta.begin(), delta.end(), next);
    std::copy(acceleration.begin(), acceleration.end(), next);
    ++emitted_;
    return row_;
}

}  // namespace sweepglass
