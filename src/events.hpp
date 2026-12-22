#pragma once

#include <cstdint>
#include <optional>

namespace sweepglass {

struct Event {
    std::uint64_t first_frame, last_frame;  // Inclusive active endpoints.
    std::uint64_t active_frames, peak_frame;
    double mean_band_power, peak_band_dbfs;
    unsigned peak_bin;  // Strongest bin on the earliest maximum-power frame.
};

// Constant-space streaming detector. Each update consumes one consecutive
// frame, starting at zero. Bridged gaps do not contribute power or hits.
class EventDetector {
public:
    EventDetector(double threshold_db, unsigned gap, unsigned minimum);
    std::optional<Event> update(double power, unsigned bin);
    std::optional<Event> finish();  // Flush once at EOF. Repeated calls are empty.

private:
    std::optional<Event> close();

    double threshold_;
    unsigned gap_, minimum_;
    std::uint64_t next_frame_ = 0;
    Event current_{};
    double peak_power_ = 0;
    long double sum_ = 0, correction_ = 0;
    bool finished_ = false;
};

}  // namespace sweepglass
