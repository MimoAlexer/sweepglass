#include "band_layout.hpp"

#include <algorithm>
#include <array>
#include <cmath>
#include <iostream>
#include <limits>
#include <random>
#include <stdexcept>

namespace {

using sweepglass::BandLayout;
using sweepglass::BandSummary;
using Rows = std::vector<BandSummary>;

void check(bool pass, const char* message) {
    if (!pass) throw std::runtime_error(message);
}

void near(double value, double expected, const char* message) {
    check(std::abs(value - expected) < 1e-10, message);
}

void append(Rows& rows, int j) {
    BandSummary band{};
    band.index = j;
    rows.push_back(band);
}

Rows sequence(int low, int high, bool dc) {
    Rows rows;
    if (dc) rows.push_back({});
    for (int j = low; j <= high; ++j) append(rows, j);
    return rows;
}

void verify(const Rows& rows, unsigned divisions) {
    const BandLayout layout(rows, divisions);
    const std::size_t first = rows.front().index ? 0 : 1;
    if (first) {
        const auto dc = layout.at(0);
        check(dc.tick && dc.width == 52 && dc.center == (rows.size() == 1 ? 701 : 161),
              "DC position and label");
    }
    if (first == rows.size()) return;
    const auto origin = static_cast<double>(*rows[first].index);
    const auto count = *rows.back().index - origin + 1;
    const double start = first ? 221 : 125;
    const double span = 1277 - start;
    double previous_right = start, previous_label = first ? 161 : -1000;
    unsigned labeled = 0;
    for (auto i = first; i < rows.size(); ++i) {
        const auto box = layout.at(i);
        const auto fraction = (*rows[i].index - origin + 0.5) / count;
        near(box.center, start + fraction * span, "fractional octave grid position");
        near(box.width, std::min(64.0, span * 0.72 / count), "bar width");
        check(box.width > 0 && box.center - box.width / 2 >= previous_right,
              "overlap or empty bar");
        previous_right = box.center + box.width / 2;
        if (box.tick) {
            check(box.center - previous_label >= 90, "labels closer than 90 px");
            previous_label = box.center;
            ++labeled;
        }
    }
    check(previous_right <= 1277 && labeled && labeled + first <= 13, "plot bounds or labels");
}

void check_geometry() {
    verify(Rows(1), 1);
    for (unsigned d : {1u, 3u, 6u, 12u, 24u}) {
        for (bool dc : {false, true}) {
            const auto single = sequence(0, 0, dc);
            verify(single, d);
            const auto bar = BandLayout(single, d).at(dc ? 1 : 0);
            check(bar.tick && bar.center == (dc ? 749 : 701) && bar.width == 64,
                  "single positive band");
            const int step = static_cast<int>(d);
            verify(sequence(-9 * step, 4 * step, dc), d);
            verify(sequence(-10 * step, 5 * step, dc), d);
            verify(sequence(-27, -5, dc), d);
            verify(sequence(1, 23, dc), d);
        }
    }
    Rows sparse(1);
    for (int j : {-122, -97, -84, -75, -61, -37, -16, 0, 12, 49}) append(sparse, j);
    verify(sparse, 12);
    const BandLayout layout(sparse, 12);
    const double step = 1056.0 / 172;
    near(layout.at(2).center - layout.at(1).center, 25 * step, "preserve empty bands");
    check(!layout.at(1).tick, "first positive band collided with DC");
    check(layout.at(8).tick, "1 kHz anchor");

    const auto thirds = sequence(-12, 12, false);
    const BandLayout every_octave(thirds, 3);
    for (std::size_t i = 0; i < thirds.size(); ++i) {
        check(every_octave.at(i).tick == (i % 3 == 0), "octave labels preferred");
    }
    Rows exact;
    for (int i = 0; i <= 60; i += 5) append(exact, i);
    append(exact, 63);  // 64 nominal positions, 18 pixels per step.
    const BandLayout packed(exact, 1);
    unsigned count = 0;
    for (std::size_t i = 0; i < exact.size(); ++i) if (packed.at(i).tick) ++count;
    check(count == 13, "exact 90 pixel gaps should fit");
    verify(exact, 1);
    Rows wide;
    append(wide, std::numeric_limits<int>::min());
    append(wide, 0);
    append(wide, std::numeric_limits<int>::max());
    verify(wide, 24);
}

// Brute-force all subsets of a small irregular grid. Verify the chosen
// octave count, anchor, endpoints and total label count against the optimum.
void check_optimality() {
    std::mt19937 rng(713);
    for (unsigned divisions : {1u, 3u, 6u, 12u, 24u}) {
        for (int sample = 0; sample < 48; ++sample) {
            const bool dc = sample % 2 != 0;
            Rows rows;
            if (dc) rows.push_back({});
            int index = -23;
            for (int i = 0; i < 10; ++i) {
                index += 1 + static_cast<int>(rng() % 10);
                append(rows, index);
            }
            verify(rows, divisions);
            const BandLayout layout(rows, divisions);
            unsigned chosen = 0;
            for (unsigned k = 0; k < 10; ++k) {
                if (layout.at(k + dc).tick) chosen |= 1u << k;
            }
            const auto score = [&](unsigned mask) {
                double last = dc ? 161 : -1000;
                std::array<unsigned, 4> result{};
                for (unsigned k = 0; k < 10; ++k) {
                    if (!(mask & (1u << k))) continue;
                    const auto center = layout.at(k + dc).center;
                    if (center - last < 90) return std::array<unsigned, 4>{};
                    last = center;
                    const int j = rows[k + dc].index.value();
                    if (j % static_cast<int>(divisions) == 0) ++result[0];
                    if (j == 0) ++result[1];
                    if (k == 0 || k == 9) ++result[2];
                    ++result[3];
                }
                return result;
            };
            const auto picked = score(chosen);
            for (unsigned mask = 0; mask < 1024; ++mask) {
                check(score(mask) <= picked, "a better spaced label set exists");
            }
        }
    }
}

void check_vertical() {
    near(BandLayout::y(0, -100), 636, "silent bar");
    near(BandLayout::y(1e-5, -100), 402, "halfway on a power dB scale");
    near(BandLayout::y(1, -100), 168, "full-scale bar");
    near(BandLayout::y(1e-9, -120, -60), 402, "custom dB midpoint");
    near(BandLayout::y(1e-5, -120, -60), 168, "custom ceiling clipping");
    near(BandLayout::y(1e-16, -120, -60), 636, "custom floor clipping");
    near(BandLayout::y(4, -100), 168, "clip positive dB values");
    for (double floor : {-240., -80., -0.01, -1e-300, -std::numeric_limits<double>::denorm_min()}) {
        double prior = 636;
        for (int i = -1074; i <= 2; ++i) {
            const auto y = BandLayout::y(std::ldexp(1.0, i), floor);
            check(std::isfinite(y) && 168 <= y && y <= prior, "monotonic vertical position");
            prior = y;
        }
        check(prior == 168, "top of vertical scale");
    }
}

template<class Error, class Function>
void rejects(Function fn) {
    try {
        fn();
    } catch (const Error&) {
        return;
    }
    throw std::runtime_error("invalid layout input accepted");
}

void check_validation() {
    rejects<std::invalid_argument>([] { BandLayout invalid({}, 3); });
    rejects<std::invalid_argument>([] { BandLayout invalid(Rows(1), 2); });
    rejects<std::invalid_argument>([] { BandLayout invalid(Rows(2), 3); });
    auto rows = sequence(1, 2, false);
    rejects<std::out_of_range>([&] { BandLayout(rows, 3).at(2); });
    rows.back().index = 1;
    rejects<std::invalid_argument>([&] { BandLayout invalid(rows, 3); });
    rows.back().index = 0;
    rejects<std::invalid_argument>([&] { BandLayout invalid(rows, 3); });
    rejects<std::invalid_argument>([] { BandLayout::y(-1, -70); });
    rejects<std::invalid_argument>([] { BandLayout::y(0, 0); });
    rejects<std::invalid_argument>([] { BandLayout::y(1, -80, -80); });
    rejects<std::invalid_argument>([] { BandLayout::y(1, -80, -90); });
    rejects<std::invalid_argument>([] { BandLayout::y(1, -80, 1); });
    rejects<std::invalid_argument>([] { BandLayout::y(1, std::numeric_limits<double>::quiet_NaN()); });
}

}  // namespace

int main() {
    try {
        check_geometry();
        check_optimality();
        check_vertical();
        check_validation();
        std::cout << "Band layout tests passed (240 exhaustive grids)\n";
    } catch (const std::exception& error) {
        std::cerr << "Band layout test failed: " << error.what() << '\n';
        return 1;
    }
}
