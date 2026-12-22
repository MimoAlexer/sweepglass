#include "onset_strip.hpp"
#include "geometry.hpp"

#include <cmath>
#include <stdexcept>

namespace sweepglass {

OnsetStrip::OnsetStrip(std::uint64_t extent, bool centers) : extent_(extent), centers_(centers) {
    if (!extent_) throw std::invalid_argument("onset strip needs a positive extent");
    groups_.reserve(columns);
}

void OnsetStrip::add(std::uint64_t position, const Flux& flux) {
    if (position >= extent_ || (!groups_.empty() && position <= groups_.back().last)) {
        throw std::invalid_argument("onset positions must increase within the display extent");
    }
    if (!std::isfinite(flux.rise) || flux.rise <= 0 || !std::isfinite(flux.fall) || flux.fall < 0) {
        throw std::invalid_argument("onset mark requires a positive finite rise and nonnegative finite fall");
    }
    const auto column = plot_column(position, columns, extent_, centers_);
    // Every prior ID consumed a distinct position below this one. Thus
    // last_id <= position < extent, so incrementing the ID cannot overflow.
    const auto id = groups_.empty() ? std::uint64_t{1} : groups_.back().last_id + 1;
    if (column != last_column_) {
        groups_.push_back({id, id, position, position, position, flux});
        last_column_ = column;
        return;
    }

    auto& mark = groups_.back();
    mark.last_id = id;
    mark.last = position;
    if (flux.rise > mark.flux.rise) {
        mark.peak = position;
        mark.flux = flux;
    }
}

}  // namespace sweepglass
