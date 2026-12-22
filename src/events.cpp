#include "events.hpp"

#include <cmath>
#include <limits>
#include <stdexcept>

namespace sweepglass {

EventDetector::EventDetector(double threshold_db, unsigned gap, unsigned minimum)
    : threshold_(threshold_db), gap_(gap), minimum_(minimum) {
    if (!(threshold_ >= -240.0 && threshold_ <= 0.0) || gap_ > 65535 ||
        minimum_ == 0 || minimum_ > std::numeric_limits<std::uint32_t>::max()) {
        throw std::invalid_argument("invalid event threshold, gap or minimum");
    }
}

std::optional<Event> EventDetector::update(double power, unsigned bin) {
    if (finished_) throw std::logic_error("event detector already finished");
    if (!(power >= 0.0) || !std::isfinite(power)) {
        throw std::invalid_argument("event band power must be finite and nonnegative");
    }
    if (next_frame_ == std::numeric_limits<std::uint64_t>::max()) {
        throw std::overflow_error("event frame counter exhausted");
    }
    const auto frame = next_frame_++;
    // Compare in the reported domain so a CSV peak used as the next
    // threshold includes that exact frame, without a dB-to-power round trip.
    const double db = power > 0.0 ? 10.0 * std::log10(power)
                                   : -std::numeric_limits<double>::infinity();
    if (db < threshold_) {
        if (current_.active_frames && frame - current_.last_frame > gap_) return close();
        return std::nullopt;
    }

    if (!current_.active_frames) current_.first_frame = frame;
    current_.last_frame = frame;
    ++current_.active_frames;
    // Compare linear powers. Distinct nearby inputs can round to the same dB.
    if (power > peak_power_) {
        peak_power_ = power;
        current_.peak_frame = frame;
        current_.peak_band_dbfs = db;
        current_.peak_bin = bin;
    }
    // Compensated summation keeps quiet active frames in a long event.
    const long double adjusted = power - correction_;
    const long double total = sum_ + adjusted;
    correction_ = (total - sum_) - adjusted;
    sum_ = total;
    return std::nullopt;
}

std::optional<Event> EventDetector::close() {
    std::optional<Event> result;
    if (current_.active_frames >= minimum_) {
        current_.mean_band_power = static_cast<double>(sum_ / current_.active_frames);
        result = current_;
    }
    current_ = {};
    peak_power_ = 0;
    sum_ = correction_ = 0;
    return result;
}

std::optional<Event> EventDetector::finish() {
    finished_ = true;
    return close();
}

}  // namespace sweepglass
