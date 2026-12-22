#include "band_layout.hpp"

#include <algorithm>
#include <array>
#include <cmath>
#include <numeric>
#include <stdexcept>

namespace sweepglass {
namespace {

constexpr double min_gap = 90;

struct Choice {
    std::array<unsigned, 5> score{};
    std::size_t previous = 0;
    bool take = false;
};

}  // namespace

BandLayout::BandLayout(const std::vector<BandSummary>& rows, unsigned divisions) {
    if (rows.empty() || (divisions != 1 && divisions != 3 && divisions != 6 &&
                         divisions != 12 && divisions != 24)) {
        throw std::invalid_argument("invalid octave plot rows or divisions");
    }
    const std::size_t first = rows.front().index ? 0 : 1;
    for (std::size_t i = first; i < rows.size(); ++i) {
        if (!rows[i].index || (i > first && *rows[i].index <= *rows[i - 1].index)) {
            throw std::invalid_argument("octave plot rows must be ordered with DC first");
        }
    }
    slots_.reserve(rows.size());
    if (first) slots_.push_back({rows.size() == 1 ? 701.0 : 161.0, 52, true});
    if (first == rows.size()) return;

    const double left = first ? 221 : 125;
    const double origin = *rows[first].index;
    const double step = (1277 - left) / (*rows.back().index - origin + 1);
    const double width = std::min(64.0, 0.72 * step);
    for (std::size_t i = first; i < rows.size(); ++i) {
        const double x = left + (*rows[i].index - origin + 0.5) * step;
        slots_.push_back({x, width, false});
    }

    // Keep DC fixed. For each positive center compare the best layout that
    // omits it with the best compatible prefix plus this label. Both cursors
    // move right, so even a densely occupied grid takes linear time.
    std::size_t begin = first;
    if (first) {
        while (begin < slots_.size() && slots_[begin].center - slots_[0].center < min_gap) ++begin;
    }
    std::vector<Choice> best(rows.size() + 1);
    std::size_t prefix = begin;
    for (auto i = begin; i < rows.size(); ++i) {
        while (prefix < i && slots_[i].center - slots_[prefix].center >= min_gap) ++prefix;
        auto score = best[prefix].score;
        const int index = *rows[i].index;
        const auto residue = static_cast<unsigned>(std::abs(index % static_cast<int>(divisions)));
        // Lexicographic priority. Favor exact octaves, the 1 kHz anchor,
        // outer bands, label count, then the simplest octave fractions.
        if (!residue) ++score[0];
        if (!index) ++score[1];
        if (i == first || i + 1 == rows.size()) ++score[2];
        ++score[3];
        score[4] += std::gcd(residue, divisions);
        if (score > best[i].score) best[i + 1] = {score, prefix, true};
        else best[i + 1] = {best[i].score, i, false};
    }
    for (auto i = rows.size(); i > begin; i = best[i].previous) {
        if (best[i].take) slots_[i - 1].tick = true;
    }
}

double BandLayout::y(double power, double floor_db, double ceiling_db) {
    if (!std::isfinite(power) || power < 0 || !std::isfinite(floor_db) ||
        !std::isfinite(ceiling_db) || ceiling_db > 0 || floor_db >= ceiling_db) {
        throw std::invalid_argument("invalid octave plot power or display range");
    }
    if (power == 0) return 636;
    // Divide bounded values first so a narrow display range cannot overflow.
    const double db = std::clamp(10 * std::log10(power), floor_db, ceiling_db);
    return 168 + 468 * ((ceiling_db - db) / (ceiling_db - floor_db));
}

}  // namespace sweepglass
