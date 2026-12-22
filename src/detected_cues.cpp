#include "detected_cues.hpp"

#include <limits>
#include <stdexcept>

namespace sweepglass {

DetectedCues::DetectedCues(std::uint64_t start, std::uint64_t samples) : start_(start) {
    if (!samples || samples > std::numeric_limits<std::uint64_t>::max() - start) {
        throw std::invalid_argument("invalid detected cue interval");
    }
    end_ = start + samples;
}

void DetectedCues::add(std::uint64_t id, std::uint64_t sample) {
    // Excluded detections neither consume space nor constrain later IDs.
    // Check both bounds before subtracting, even for selections near UINT64_MAX.
    if (sample < start_ || sample > end_) return;
    if (points_.size() >= CueTable::limit) {
        throw std::runtime_error("detected cue table exceeds 65536 points");
    }
    constexpr auto limit = std::numeric_limits<std::uint32_t>::max();
    if (!id || id > limit) throw std::runtime_error("detected cue ID must be in 1..4294967295");
    const auto offset = sample - start_;
    if (offset > limit) throw std::runtime_error("detected cue sample offset exceeds 32 bits");
    if (!points_.empty() && (id <= points_.back().id || offset < points_.back().sample)) {
        throw std::runtime_error("detected cue IDs must increase and samples must not decrease");
    }
    const auto relative = static_cast<std::uint32_t>(offset);
    points_.push_back({static_cast<std::uint32_t>(id), relative, relative});
}

}  // namespace sweepglass
