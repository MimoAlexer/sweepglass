#include "triad_sequence.hpp"

#include <limits>
#include <stdexcept>

namespace sweepglass {

TriadSequence::TriadSequence(unsigned gap, unsigned minimum) : gap_(gap), minimum_(minimum) {
    if (gap > 65535 || !minimum) throw std::invalid_argument("invalid triad gap or minimum");
}

void TriadSequence::Sum::add(double x) {
    const auto adjusted = x - correction;
    const auto next = total + adjusted;
    correction = (next - total) - adjusted;
    total = next;
}

std::optional<TriadSpan> TriadSequence::update(const TriadResult& observation) {
    if (finished_) throw std::logic_error("triad sequence already finished");
    if (next_frame_ == std::numeric_limits<std::uint64_t>::max()) {
        throw std::overflow_error("triad frame counter exhausted");
    }
    if (!observation.detected) {
        const auto frame = next_frame_++;
        if (current_.detected_frames && frame - current_.last_frame > gap_) return close();
        return std::nullopt;
    }
    const auto fraction = [](double x) { return x >= 0 && x <= 1; };
    if (observation.root >= 12 || !fraction(observation.coverage) ||
        !fraction(observation.margin) || !fraction(observation.weakest)) {
        throw std::invalid_argument("invalid triad detection");
    }

    // A conflicting detection always starts a new span on this same frame,
    // even if the previous span is too short to report.
    std::optional<TriadSpan> ready;
    if (current_.detected_frames &&
        (current_.root != observation.root || current_.minor != observation.minor)) {
        ready = close();
    }
    const auto frame = next_frame_++;
    if (!current_.detected_frames) {
        current_.root = observation.root;
        current_.minor = observation.minor;
        current_.first_frame = frame;
    }
    current_.last_frame = frame;
    ++current_.detected_frames;
    coverage_.add(observation.coverage);
    margin_.add(observation.margin);
    weakest_.add(observation.weakest);
    return ready;
}

std::optional<TriadSpan> TriadSequence::close() {
    std::optional<TriadSpan> ready;
    const auto count = current_.detected_frames;
    if (count >= minimum_) {
        current_.mean_coverage = static_cast<double>(coverage_.total / count);
        current_.mean_margin = static_cast<double>(margin_.total / count);
        current_.mean_weakest = static_cast<double>(weakest_.total / count);
        ready = current_;
    }
    current_ = {};
    coverage_ = margin_ = weakest_ = {};
    return ready;
}

std::optional<TriadSpan> TriadSequence::finish() {
    if (finished_) return std::nullopt;
    finished_ = true;
    return close();
}

}  // namespace sweepglass
