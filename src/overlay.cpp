#include "overlay.hpp"
#include "geometry.hpp"

#include <algorithm>
#include <cmath>
#include <stdexcept>
#include <utility>

namespace sweepglass {

TrackOverlay::TrackOverlay(unsigned limit, unsigned max_gap, std::uint64_t frames,
                           unsigned first_display_bin, unsigned last_display_bin)
    : limit_(limit), max_gap_(max_gap), frames_(frames),
      lower_(first_display_bin - 0.5), upper_(last_display_bin + 0.5) {
    if (!limit || limit > max_traces || max_gap > 12 || !frames ||
        first_display_bin > last_display_bin || last_display_bin > 32768) {
        throw std::invalid_argument("invalid overlay limits");
    }
    leaders_.reserve(limit + 1);
}

void TrackOverlay::Candidate::add(std::uint64_t frame, unsigned gap,
                                  const Detection& detection, unsigned x) {
    if (!trace.hits || gap || frame != last_visible + 1) ++run;
    last_visible = frame;
    ++trace.hits;
    trace.score += detection.amplitude * detection.amplitude;
    const Sample sample{frame, run, detection.bin};
    if (x != column) {
        flush();
        bucket.fill(sample);
        column = x;
        return;
    }
    if (sample.bin < bucket[1].bin) bucket[1] = sample;
    if (sample.bin > bucket[2].bin) bucket[2] = sample;
    bucket[3] = sample;
}

void TrackOverlay::Candidate::flush() {
    if (column == columns) return;
    // The two extrema can occur in either order. Multiple roles may point
    // to one observation, so deduplicate before adding polyline vertices.
    if (bucket[1].frame > bucket[2].frame) std::swap(bucket[1], bucket[2]);
    auto& points = trace.points;
    for (const auto& sample : bucket) {
        if (!points.empty() && sample.frame == points.back().frame) continue;
        if (points.size() == points.capacity()) {
            const auto capacity = std::max<std::size_t>(4, 2 * points.capacity());
            points.reserve(std::min<std::size_t>(capacity, 4 * columns));
        }
        points.push_back({sample.frame, sample.bin, saved_run != sample.run});
        saved_run = sample.run;
    }
}

void TrackOverlay::finalize(Candidate& candidate) {
    auto& trace = candidate.trace;
    if (trace.hits < min_hits) return;
    trace.score *= static_cast<double>(trace.hits);
    // This is (number of visible observations × RMS peak amplitude) squared.
    const auto better = [](const Trace& a, const Trace& b) {
        if (a.score != b.score) return a.score > b.score;
        if (a.hits != b.hits) return a.hits > b.hits;
        return a.id < b.id;
    };
    if (leaders_.size() == limit_ && !better(trace, leaders_.back())) return;
    candidate.flush();
    const auto at = std::lower_bound(leaders_.begin(), leaders_.end(), trace, better);
    leaders_.insert(at, std::move(trace));
    if (leaders_.size() > limit_) leaders_.pop_back();
}

void TrackOverlay::update(std::uint64_t frame, const std::vector<Detection>& detections,
                          const std::vector<Association>& links) {
    if (frame != next_ || frame >= frames_ || detections.size() != links.size() || links.size() > 32) {
        throw std::invalid_argument("invalid overlay frame");
    }
    for (std::size_t i = 0; i < links.size(); ++i) {
        const auto& detection = detections[i];
        const auto& link = links[i];
        if (!link.id || !std::isfinite(detection.bin) || !std::isfinite(detection.amplitude) ||
            !(detection.amplitude > 0)) {
            throw std::invalid_argument("invalid overlay observation");
        }
        auto& candidate = live_[link.id];
        if (candidate.trace.id && candidate.last_seen == frame) {
            throw std::invalid_argument("duplicate overlay track in one frame");
        }
        candidate.trace.id = link.id;
        candidate.last_seen = frame;
        if (detection.bin < lower_ || detection.bin > upper_) continue;
        const auto x = plot_column(frame, columns, frames_, true);
        candidate.add(frame, link.gap, detection, x);
    }
    // Retire an unmatched track after its last permitted gap, preserving
    // enough history for a match immediately following that gap.
    for (auto it = live_.begin(); it != live_.end();) {
        if (frame - it->second.last_seen > max_gap_) {
            finalize(it->second);
            it = live_.erase(it);
        } else ++it;
    }
    ++next_;
}

std::vector<Trace> TrackOverlay::finish() {
    if (next_ != frames_) throw std::logic_error("incomplete overlay");
    for (auto& entry : live_) finalize(entry.second);
    live_.clear();
    return std::move(leaders_);
}

}  // namespace sweepglass
