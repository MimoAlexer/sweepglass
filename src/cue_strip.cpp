#include "cue_strip.hpp"

#include <algorithm>
#include <limits>
#include <stdexcept>

namespace sweepglass {

CueStrip::CueStrip(const CueTable& table, std::uint64_t start, std::uint64_t samples,
                   std::uint64_t frames, unsigned window, unsigned hop, bool spectrogram) {
    if (!samples || samples > std::numeric_limits<std::uint64_t>::max() - start ||
        (spectrogram && !frames)) {
        throw std::invalid_argument("invalid cue strip extent");
    }
    const bool centered = spectrogram && frames > 1;
    if (centered && (!hop || hop > window)) throw std::invalid_argument("invalid cue strip hop");

    // Work in half samples for frame-centered plots, so an odd hop retains
    // its exact half-sample boundaries. Keep the denominator factored.
    const std::uint64_t shift = centered ? window - hop : 0;
    const auto stride = centered ? std::uint64_t{2} * hop : 1;
    const auto cells = centered ? frames : samples;
    const auto span = static_cast<double>(stride) * static_cast<double>(cells);
    const auto end = start + samples;
    groups_.reserve(std::min<std::size_t>(columns, table.points().size()));
    unsigned previous = columns;
    for (const auto& cue : table.points()) {
        if (cue.sample < start) continue;
        if (cue.sample > end) break;
        const auto position = (cue.sample - start) * (centered ? 2u : 1u);
        const bool before = position < shift;
        const auto x = before ? 0 : position - shift;
        // x > stride*cells iff floor((x-1)/stride) >= cells. Sequential
        // integer division likewise gives the exact bucket without forming
        // that product. The 32-bit source offset bounds x*columns to 41 bits.
        const bool after = x && (x - 1) / stride >= cells;
        const auto bucket = x * columns / stride / cells;
        const auto column = static_cast<unsigned>(std::min<std::uint64_t>(bucket, columns - 1));
        if (column != previous) {
            const double fraction = after ? 1.0 : static_cast<double>(x) / span;
            groups_.push_back({cue.id, cue.id, cue.sample, cue.sample, 0, 0, 0, fraction});
            previous = column;
        }
        auto& group = groups_.back();
        group.last_id = cue.id;
        group.last_sample = cue.sample;
        ++group.count;
        if (before) ++group.before;
        if (after) ++group.after;
    }
}

}  // namespace sweepglass
