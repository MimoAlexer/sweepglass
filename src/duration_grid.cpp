#include "duration_grid.hpp"
#include "window.hpp"

#include <stdexcept>

namespace sweepglass {

std::optional<unsigned> rounded_samples(std::uint64_t ns, unsigned rate, bool even) {
    constexpr std::uint64_t billion = 1'000'000'000;
    const unsigned step = even ? 2u : 1u;
    const auto unit = step * billion;

    // The first rejected upper midpoint is 65537 samples for a window
    // or 65536.5 for a hop. Divide the last acceptable numerator first,
    // so the product below is always small even for a uint64_t duration.
    const auto last = 65536 * billion + unit / 2 - 1;
    if (!rate || ns > last / rate) return std::nullopt;
    const auto numerator = ns * rate;
    const auto units = numerator / unit + (numerator % unit >= unit / 2);
    const auto samples = static_cast<unsigned>(units) * step;
    if (samples < (even ? 16u : 1u)) return std::nullopt;
    return samples;
}

unsigned automatic_fft(unsigned window) {
    return static_cast<unsigned>(covering_transform(window));
}

}  // namespace sweepglass
