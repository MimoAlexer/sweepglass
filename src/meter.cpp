#include "meter.hpp"

#include <algorithm>
#include <cmath>
#include <limits>
#include <stdexcept>

namespace sweepglass {
namespace {

// Kahan accumulation. The represented value is total - error.
void accumulate(long double value, long double& total, long double& error) {
    const long double adjusted = value - error;
    const long double next = total + adjusted;
    error = (next - total) - adjusted;
    total = next;
}

}  // namespace

ChannelMeter::ChannelMeter(unsigned valid_bits) {
    if (valid_bits < 1 || valid_bits > 32) {
        throw std::invalid_argument("channel meter requires 1 to 32 valid bits");
    }
    positive_rail_ = 1.0 - std::ldexp(1.0, 1 - static_cast<int>(valid_bits));
}

void ChannelMeter::add(double sample) {
    if (!(sample >= -1.0 && sample <= positive_rail_)) {
        throw std::invalid_argument("channel sample outside PCM range");
    }
    if (stats_.samples == std::numeric_limits<std::uint64_t>::max()) {
        throw std::overflow_error("channel sample counter exhausted");
    }

    if (!stats_.samples) stats_.minimum = stats_.maximum = sample;
    stats_.minimum = std::min(stats_.minimum, sample);
    stats_.maximum = std::max(stats_.maximum, sample);
    const double magnitude = std::abs(sample);
    if (magnitude > stats_.peak) {
        stats_.peak = magnitude;
        stats_.peak_index = stats_.samples;
    }

    // In one-bit PCM, zero is also the positive rail.
    if (sample == 0.0) ++stats_.zero_samples;
    if (sample == -1.0 || sample == positive_rail_) {
        if (sample == -1.0) ++stats_.negative_rail_samples;
        else ++stats_.positive_rail_samples;
        run_ = sample == previous_ ? run_ + 1 : 1;
        stats_.longest_rail_run = std::max(stats_.longest_rail_run, run_);
    } else {
        run_ = 0;
    }
    previous_ = sample;
    ++stats_.samples;

    // An independent sum preserves a tiny DC residual after cancellation.
    accumulate(sample, sum_, sum_error_);
    // Welford's centered moment avoids subtracting nearly equal powers.
    // Apply the mean correction *after* each subtraction so small changes
    // still contribute when the mean itself rounds to the old value.
    const long double delta = (sample - mean_) + mean_error_;
    accumulate(delta / stats_.samples, mean_, mean_error_);
    const long double residual = (sample - mean_) + mean_error_;
    accumulate(delta * residual, m2_, m2_error_);
}

ChannelStats ChannelMeter::result() const {
    auto result = stats_;
    if (result.samples) {
        const long double dc = (sum_ - sum_error_) / result.samples;
        const long double ac = std::sqrt((m2_ - m2_error_) / result.samples);
        result.dc_offset = static_cast<double>(dc);
        result.ac_rms = static_cast<double>(ac);
        result.rms = static_cast<double>(std::hypot(dc, ac));
    }
    return result;
}

}  // namespace sweepglass
