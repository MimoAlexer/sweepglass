#include "triad.hpp"

#include <algorithm>
#include <cmath>
#include <limits>
#include <stdexcept>

namespace sweepglass {

TriadResult classify_triad(const std::array<long double, 12>& power, double floor_db) {
    if (!(floor_db >= -240 && floor_db <= 0)) throw std::invalid_argument("invalid triad floor");
    long double largest = 0;
    for (auto x : power) {
        if (x < 0 || !std::isfinite(x)) throw std::invalid_argument("invalid chroma power for triads");
        largest = std::max(largest, x);
    }
    if (!largest) return {};

    // Preserve ordinary arithmetic. If even summing twelve finite powers
    // could overflow, scale by an exact power of two. Such frames already
    // exceed every supported floor, and the ratios do not change.
    auto bins = power;
    if (largest > std::numeric_limits<long double>::max() / 16) {
        for (auto& x : bins) x /= 16;
    }
    long double total = 0, correction = 0;
    for (auto x : bins) {
        const auto y = x - correction;
        const auto next = total + y;
        correction = (next - total) - y;
        total = next;
    }

    TriadResult out{};
    long double best = 0, second = 0, weakest = 0;
    for (unsigned root = 0; root < 12; ++root) {
        for (unsigned third : {4u, 3u}) {
            auto a = bins[root], b = bins[(root + third) % 12], c = bins[(root + 7) % 12];
            // Add the two smallest terms first. Identical triples in a
            // different order give exactly equal scores.
            if (a > b) std::swap(a, b);
            if (b > c) std::swap(b, c);
            if (a > b) std::swap(a, b);
            const long double score = (a + b) + c;
            if (score > best) {
                second = best;
                best = score;
                weakest = a;
                out.root = root;
                out.minor = third == 3;
            } else if (score > second) {
                second = score;
            }
        }
    }

    // Subtract unrounded powers before normalizing. Subtracting two
    // separately rounded coverages can reject an exact 8% lead.
    out.coverage = static_cast<double>(best / total);
    out.margin = static_cast<double>((best - second) / total);
    out.weakest = static_cast<double>(weakest / total);
    // Match the other dBFS gates' binary64 power convention. In particular,
    // a nominal total of 1 rounded down one long-double ULP still meets
    // a 0 dBFS floor. All powers above 1 already pass that highest floor.
    const double level = static_cast<double>(std::min(1.0L, total));
    out.detected = level > 0 && 10 * std::log10(level) >= floor_db &&
                   out.coverage >= .70 && out.margin >= .08 && out.weakest >= .10;
    return out;
}

}  // namespace sweepglass
