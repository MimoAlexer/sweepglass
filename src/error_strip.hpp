#pragma once

#include <cstdint>
#include <vector>

namespace sweepglass {

struct ErrorGroup {
    std::uint64_t first_id, last_id;  // Inclusive one-based error IDs.
    std::uint64_t first, end;         // Original half-open selection offsets.
    double left, right;               // Clipped display fractions in [0,1].
    bool before, after;               // Any portion outside the visible axis.
};

// Submit disjoint half-open intervals in order. Only the display coalesces
// errors separated by less than one SVG unit on the clipped timeline.
class ErrorStrip {
public:
    static constexpr unsigned width = 1152;
    ErrorStrip(std::uint64_t samples, std::uint64_t frames, unsigned window, unsigned hop,
               bool spectrogram);
    void add(std::uint64_t first, std::uint64_t end);
    const std::vector<ErrorGroup>& groups() const { return groups_; }

private:
    std::uint64_t samples_, shift_, span_, separation_, previous_right_ = 0;
    long double extent_;
    std::vector<ErrorGroup> groups_;
};

}  // namespace sweepglass
