#include "overlay.hpp"

#include <algorithm>
#include <array>
#include <cmath>
#include <cstdint>
#include <iostream>
#include <stdexcept>
#include <vector>

namespace {

using sweepglass::Association;
using sweepglass::Detection;
using sweepglass::Trace;
using sweepglass::TrackOverlay;
using U64 = std::uint64_t;

void check(bool pass, const char* message) {
    if (!pass) throw std::runtime_error(message);
}

void point(const Trace& trace, std::size_t index, U64 frame, double bin, bool move) {
    const auto& p = trace.points.at(index);
    check(p.frame == frame && std::abs(p.bin - bin) < 1e-10, "wrong frame or bin");
    check(p.move == move, "incorrect subpath boundary");
}

void check_ranking() {
    TrackOverlay overlay(4, 0, 19, 0, 64);
    for (U64 f = 0; f < 19; ++f) {
        std::vector<Detection> d;
        std::vector<Association> a;
        const auto add = [&](U64 id, U64 start, double amplitude) {
            d.push_back({5.0 * static_cast<double>(id), amplitude});
            a.push_back({id, f - start + 1, 0});
        };
        // IDs 1, 2 and 3 tie on score. More hits win, then lower ID.
        if (f < 4) {
            add(1, 0, 0.25);
            add(2, 0, 0.25);
        }
        if (f < 8) add(3, 0, 0.125);
        if (f == 8 || f == 9) add(4, 8, 1.0);  // Too short despite high power.
        if (f >= 16) {
            add(5, 16, 0.5);
            add(6, 16, f == 16 ? 0.25 : 0.5);
        }
        overlay.update(f, d, a);
    }
    const auto result = overlay.finish();
    const std::array<U64, 4> ids{5, 6, 3, 1};
    const std::array<U64, 4> hits{3, 3, 8, 4};
    const std::array<double, 4> scores{2.25, 1.6875, 1.0, 1.0};
    check(result.size() == ids.size(), "display cap");
    for (std::size_t i = 0; i < result.size(); ++i) {
        check(result[i].id == ids[i] && result[i].hits == hits[i], "ranking or EOF flush");
        check(result[i].score == scores[i], "wrong length and power score");
    }
}

void check_visibility() {
    // A log plot can have first display bin 1 while the tracker still sees DC.
    const std::array<double, 10> bins{0, 0.5, 1.5, 0, 3.5, 4.5, 4.501, 4.0, 4.25, 0};
    TrackOverlay overlay(2, 1, bins.size(), 1, 4);
    for (std::size_t f = 0; f < bins.size(); ++f) {
        const double amp = bins[f] >= 0.5 && bins[f] <= 4.5 ? 0.5 : 1.0;
        overlay.update(f, {{bins[f], amp}}, {{1, f + 1, 0}});
    }
    const auto result = overlay.finish();
    check(result.size() == 1, "missing cropped trajectory");
    const auto& t = result.front();
    check(t.hits == 6 && t.score == 9.0 && t.points.size() == 6, "hidden observations counted");
    point(t, 0, 1, 0.5, true);
    point(t, 1, 2, 1.5, false);
    point(t, 2, 4, 3.5, true);
    point(t, 3, 5, 4.5, false);
    point(t, 4, 7, 4.0, true);
    point(t, 5, 8, 4.25, false);

    TrackOverlay small(1, 0, 4, 1, 1);
    small.update(0, {{0, 1}}, {{1, 1, 0}});
    small.update(1, {{1, 1}}, {{1, 2, 0}});
    small.update(2, {{1, 1}}, {{1, 3, 0}});
    small.update(3, {}, {});
    check(small.finish().empty(), "minimum applies to visible hits only");
}

void check_crossing() {
    TrackOverlay overlay(2, 1, 10, 90, 120);
    for (U64 f = 0; f < 10; ++f) {
        const double step = 0.5 * static_cast<double>(f);
        std::vector<Detection> d{{100.125 + step, f < 5 ? 0.625 : 0.25},
                                 {104.875 - step, f < 5 ? 0.25 : 0.625}};
        std::vector<Association> a{{1, f + 1, 0}, {2, f + 1, 0}};
        if (f >= 5) {
            std::reverse(d.begin(), d.end());
            std::reverse(a.begin(), a.end());
        }
        overlay.update(f, d, a);
    }
    const auto result = overlay.finish();
    check(result.size() == 2 && result[0].id == 1 && result[1].id == 2, "crossing IDs");
    for (std::size_t f = 0; f < 10; ++f) {
        const double step = 0.5 * static_cast<double>(f);
        point(result[0], f, f, 100.125 + step, f == 0);
        point(result[1], f, f, 104.875 - step, f == 0);
    }
}

void check_subpixel_gap() {
    constexpr U64 frames = 11520;  // Ten frames share one plot column.
    const std::array<double, 10> bins{10, 5, 9, 7, 0, 12, 14, 16, 13, 11};
    TrackOverlay overlay(1, 1, frames, 0, 20);
    U64 hits = 0;
    for (U64 f = 0; f < frames; ++f) {
        if (f >= bins.size() || f == 4) {
            overlay.update(f, {}, {});
        } else {
            overlay.update(f, {{bins[f], 0.5}}, {{1, ++hits, f == 5 ? 1u : 0u}});
        }
    }
    const auto result = overlay.finish();
    check(result.size() == 1, "retired trace lost");
    const auto& t = result.front();
    check(t.hits == 9 && t.score == 20.25 && t.points.size() == 4, "same-column thinning");
    point(t, 0, 0, 10, true);
    point(t, 1, 1, 5, false);
    // Frame 5 began the new run but was discarded. The first retained point
    // in that run must still start a separate SVG subpath.
    point(t, 2, 7, 16, true);
    point(t, 3, 9, 11, false);
}

void check_long_run() {
    constexpr U64 frames = 1152 * 19 + 317;
    TrackOverlay overlay(1, 0, frames, 0, 128);
    const auto bin = [](U64 f) { return 100.0 + static_cast<double>(f * 17 % 61) / 4.0; };
    // Offline reference using exact integer arithmetic for the bucket assignment.
    std::vector<std::vector<U64>> columns(1152);
    double power = 0;
    for (U64 f = 0; f < frames; ++f) {
        const double amp = static_cast<double>(1 + f % 3) / 8.0;
        power += amp * amp;
        columns.at((2 * f + 1) * 576 / frames).push_back(f);
        overlay.update(f, {{bin(f), amp}}, {{1, f + 1, 0}});
    }
    const auto result = overlay.finish();
    check(result.size() == 1, "long trace lost at EOF");
    const auto& t = result.front();
    check(t.hits == frames && t.score == static_cast<double>(frames) * power,
          "score based on thinned points");
    check(t.points.size() <= 4 * columns.size(), "unbounded trace storage");
    std::size_t expected = 0;
    for (const auto& column : columns) {
        const auto extremes = std::minmax_element(column.begin(), column.end(),
            [&](U64 a, U64 b) { return bin(a) < bin(b); });
        std::array<U64, 4> keep{column.front(), *extremes.first, *extremes.second, column.back()};
        std::sort(keep.begin(), keep.end());
        const auto end = std::unique(keep.begin(), keep.end());
        for (auto it = keep.begin(); it != end; ++it) {
            point(t, expected, *it, bin(*it), expected == 0);
            ++expected;
        }
    }
    check(t.points.size() == expected, "repeated retained frame");
}

void check_dense() {
    // Sixty successive batches of 32 simultaneous IDs. The winning six
    // arrive at the end and must displace all earlier finalists.
    TrackOverlay overlay(6, 0, 180, 0, 64);
    for (U64 f = 0; f < 180; ++f) {
        std::vector<Detection> d;
        std::vector<Association> a;
        for (U64 j = 0; j < 32; ++j) {
            const double amp = f < 177 ? 0.125 : static_cast<double>(32 - j) / 32;
            d.push_back({static_cast<double>(2 * j + 1), amp});
            a.push_back({(f / 3) * 32 + j + 1, f % 3 + 1, 0});
        }
        overlay.update(f, d, a);
    }
    const auto result = overlay.finish();
    check(result.size() == 6, "dense overlay limit");
    for (std::size_t j = 0; j < result.size(); ++j) {
        check(result[j].id == 59 * 32 + j + 1 && result[j].hits == 3, "late dense winner");
    }
}

}  // namespace

int main() {
    try {
        check_ranking();
        check_visibility();
        check_crossing();
        check_subpixel_gap();
        check_long_run();
        check_dense();
        std::cout << "Overlay tests passed\n";
    } catch (const std::exception& error) {
        std::cerr << "Overlay test failed: " << error.what() << '\n';
        return 1;
    }
}
