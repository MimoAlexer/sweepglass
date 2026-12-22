#include "mfcc.hpp"

#include <algorithm>
#include <cmath>
#include <cstddef>
#include <stdexcept>

namespace sweepglass {

Mfcc::Mfcc(unsigned bands, unsigned count, double floor_db) {
    if (!count || count > bands || bands > 256 || !(floor_db >= -240 && floor_db <= 0)) {
        throw std::invalid_argument("invalid MFCC dimensions or power floor");
    }
    floor_ = std::pow(10.0L, static_cast<long double>(floor_db) / 10);
    log_floor_ = std::log(floor_);
    root_ = std::sqrt(static_cast<long double>(bands));
    centered_.resize(bands);
    output_.resize(count);

    // Row zero is constant. Precompute only the remaining normalized rows.
    const long double step = std::acos(-1.0L) / bands;
    const long double scale = std::sqrt(2.0L / bands);
    basis_.reserve((count - 1) * bands);
    for (unsigned k = 1; k < count; ++k) {
        for (unsigned j = 0; j < bands; ++j) {
            basis_.push_back(scale * std::cos(step * (j + .5L) * k));
        }
    }
}

const std::vector<double>& Mfcc::analyze(const std::vector<long double>& powers) {
    if (powers.size() != centered_.size()) throw std::invalid_argument("wrong MFCC power count");
    for (const auto power : powers) {
        if (!std::isfinite(power) || power < 0) throw std::invalid_argument("invalid MFCC power");
    }

    // Every higher row sums to zero. Remove a common value before the dot
    // products to avoid cosine roundoff leaking a constant floor into them.
    const auto log_power = [this](long double p) { return p <= floor_ ? log_floor_ : std::log(p); };
    const auto first = log_power(powers.front());
    long double sum = 0;
    bool constant = true;
    for (std::size_t j = 1; j < powers.size(); ++j) {
        centered_[j] = log_power(powers[j]) - first;
        sum += centered_[j];
        if (centered_[j] != 0) constant = false;
    }
    const auto mean = first + sum / powers.size();
    output_[0] = static_cast<double>(root_ * mean);
    if (constant) {
        std::fill(output_.begin() + 1, output_.end(), 0.0);
        return output_;
    }
    for (std::size_t k = 1; k < output_.size(); ++k) {
        const auto* row = basis_.data() + (k - 1) * powers.size();
        long double coefficient = 0;
        for (std::size_t j = 1; j < powers.size(); ++j) coefficient += centered_[j] * row[j];
        output_[k] = static_cast<double>(coefficient);
    }
    return output_;
}

}  // namespace sweepglass
