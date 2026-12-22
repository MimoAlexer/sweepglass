#include "error_strip.hpp"

#include <algorithm>
#include <cmath>
#include <iostream>
#include <limits>
#include <random>
#include <stdexcept>

namespace {
using namespace sweepglass;
using U64 = std::uint64_t;
constexpr U64 maximum = std::numeric_limits<std::int64_t>::max();

void check(bool ok, const char* message) {
    if (!ok) throw std::runtime_error(message);
}

template<class Fn> void reject(Fn op) {
    try { op(); } catch (const std::invalid_argument&) { return; }
    throw std::runtime_error("invalid strip operation accepted");
}

void same(const ErrorGroup& actual, const ErrorGroup& expected) {
    check(actual.first_id == expected.first_id && actual.last_id == expected.last_id
          && actual.first == expected.first && actual.end == expected.end, "group bounds or IDs");
    check(actual.before == expected.before && actual.after == expected.after, "edge clipping flags");
    check(actual.left >= 0 && actual.left <= actual.right && actual.right <= 1 &&
          std::abs(actual.left - expected.left) < 2e-16 &&
          std::abs(actual.right - expected.right) < 2e-16, "display fractions");
}

void endpoints() {
    ErrorStrip visible(60, 6, 16, 8, true);  // Visible extent [4,52].
    check(visible.groups().empty(), "initially empty");
    visible.add(4, 52);
    same(visible.groups().at(0), {1, 1, 4, 52, 0, 1, false, false});
    ErrorStrip whole(60, 6, 16, 8, true);
    whole.add(0, 60);
    same(whole.groups().at(0), {1, 1, 0, 60, 0, 1, true, true});

    ErrorStrip edges(60, 6, 16, 8, true);
    edges.add(0, 1);
    edges.add(3, 4);
    edges.add(5, 6);
    edges.add(50, 51);
    edges.add(52, 54);
    edges.add(56, 60);
    const auto& groups = edges.groups();
    check(groups.size() == 4, "coalesce fully clipped intervals");
    same(groups.at(0), {1, 2, 0, 4, 0, 0, true, false});
    same(groups.at(1), {3, 3, 5, 6, 1. / 48, 2. / 48, false, false});
    same(groups.at(2), {4, 4, 50, 51, 46. / 48, 47. / 48, false, false});
    same(groups.at(3), {5, 6, 52, 60, 1, 1, false, true});

    // Even non-power-of-two window, odd hop. The axis starts at 6.5.
    ErrorStrip odd(53, 8, 18, 5, true);
    odd.add(0, 2);
    odd.add(6, 7);
    odd.add(46, 47);
    odd.add(50, 51);
    check(odd.groups().size() == 2, "coalesce clipped and partially visible intervals");
    same(odd.groups().front(), {1, 2, 0, 7, 0, .5 / 40, true, false});
    same(odd.groups().back(), {3, 4, 46, 51, 39.5 / 40, 1, false, true});

    for (bool spectrum : {false, true}) {
        ErrorStrip samples(60, spectrum ? 1 : 6, 64, 8, spectrum);
        samples.add(1, 59);
        same(samples.groups().front(), {1, 1, 1, 59, 1. / 60, 59. / 60, false, false});
    }
}

void thresholds() {
    static_assert(ErrorStrip::width == 1152);
    for (unsigned frames : {191u, 192u, 193u}) {
        // The first clipped gap is half a sample, exactly one SVG unit at 192 frames.
        ErrorStrip strip(16 + 3 * (frames - 1), frames, 16, 3, true);
        strip.add(0, 2);
        strip.add(7, 8);
        check(strip.groups().size() == (frames > 192 ? 1u : 2u), "strict half-sample gap");
    }
    const U64 unit = (maximum - 15) / 1152;
    for (bool centered : {false, true}) {
        for (U64 extra : {0u, 1u}) {
            const auto extent = unit * 1152 + extra;
            ErrorStrip strip(extent + (centered ? 15 : 0), extent, 16, 1, centered);
            strip.add(8, 9);
            strip.add(8 + unit, 9 + unit);      // gap unit - 1
            strip.add(9 + 2 * unit, 10 + 2 * unit);  // gap unit
            strip.add(11 + 3 * unit, 12 + 3 * unit); // gap unit + 1
            check(strip.groups().size() == (extra ? 2u : 3u), "huge strict threshold");
            check(strip.groups().front().last_id == (extra ? 3u : 2u), "huge exact IDs");
        }
    }
    ErrorStrip huge(maximum, maximum, 65536, 65536, true);
    huge.add(0, 1);
    huge.add(maximum - 1, maximum);
    check(huge.groups().size() == 1, "oversized factored display span");
    same(huge.groups().front(), {1, 2, 0, maximum, 0, 1. / 65536, false, false});
}

void random_reference() {
    // Small coordinates allow an independent direct product in sample units.
    std::mt19937 rng(3821);
    for (unsigned test = 0; test < 200; ++test) {
        const unsigned window = 16 + 2 * static_cast<unsigned>(rng() % 35);
        const unsigned hop = 1 + static_cast<unsigned>(rng() % window);
        const unsigned frames = 2 + static_cast<unsigned>(rng() % 501);
        const U64 n = window + (frames - 1) * hop + rng() % hop;
        const bool spectrum = test % 3 != 0;
        const long double origin = spectrum ? (window - hop) / 2.0L : 0;
        const long double length = spectrum ? frames * hop : n;
        const auto clip = [&](U64 pos) { return std::clamp(pos - origin, 0.0L, length); };
        ErrorStrip strip(n, frames, window, hop, spectrum);
        std::vector<ErrorGroup> oracle;
        U64 index = 0;
        for (U64 first = 0; first < n;) {
            const U64 end = std::min<U64>(n, first + 1 + rng() % 9);
            strip.add(first, end);
            ++index;
            const double left = static_cast<double>(clip(first) / length);
            const double right = static_cast<double>(clip(end) / length);
            if (!oracle.empty() && (clip(first) - clip(oracle.back().end)) * 1152 < length) {
                auto& prior = oracle.back();
                prior.last_id = index;
                prior.end = end;
                prior.right = right;
                prior.after = end > origin + length;
            } else {
                oracle.push_back({index, index, first, end, left, right, first < origin,
                                  end > origin + length});
            }
            first = end + rng() % 31;
        }
        check(strip.groups().size() == oracle.size(), "random grouping");
        for (std::size_t i = 0; i < oracle.size(); ++i) same(strip.groups()[i], oracle[i]);
    }
}

void bounds() {
    ErrorStrip dense(65536, 2, 16, 8, false);
    for (unsigned i = 0; i < 65536; ++i) dense.add(i, i + 1);
    check(dense.groups().size() == 1, "dense stream");
    same(dense.groups().front(), {1, 65536, 0, 65536, 0, 1, false, false});
    ErrorStrip full(1152 * 1152, 1, 16, 8, false);
    for (unsigned i = 0; i < 1152; ++i) full.add(i * 1153, i * 1153 + 1);
    check(full.groups().size() == 1152 && full.groups().back().right == 1, "display capacity");

    reject([] { ErrorStrip strip(0, 1, 16, 8, true); });
    reject([] { ErrorStrip strip(maximum + 1, 1, 16, 8, true); });
    reject([] { ErrorStrip strip(60, 0, 16, 8, true); });
    reject([] { ErrorStrip strip(60, 2, 16, 0, true); });
    reject([] { ErrorStrip strip(60, 2, 16, 17, true); });
    reject([] { ErrorStrip strip(60, 2, 17, 1, true); });
    ErrorStrip strip(60, 6, 16, 8, true);
    strip.add(10, 20);
    reject([&] { strip.add(20, 20); });
    reject([&] { strip.add(19, 33); });
    reject([&] { strip.add(0, 1); });
    reject([&] { strip.add(55, 61); });
    strip.add(20, 21);
    same(strip.groups().at(0), {1, 2, 10, 21, 6. / 48, 17. / 48, false, false});
}
}  // namespace

int main() {
    endpoints();
    thresholds();
    random_reference();
    bounds();
    std::cout << "error strip tests passed\n";
}
