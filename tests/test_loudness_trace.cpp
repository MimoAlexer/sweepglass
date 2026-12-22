#include "loudness_trace.hpp"

#include <algorithm>
#include <cmath>
#include <iostream>
#include <limits>
#include <random>
#include <set>
#include <stdexcept>

namespace {
using namespace sweepglass;
using Rows = std::vector<LoudnessTick>;
using Points = std::vector<LoudnessPoint>;

void check(bool pass, const char* message) {
    if (!pass) throw std::runtime_error(message);
}

template<class Error, class Fn> void reject(Fn op) {
    try { op(); } catch (const Error&) { return; }
    throw std::runtime_error("invalid loudness trace operation accepted");
}

void same(const Points& a, const Points& b) {
    check(a.size() == b.size(), "trace length");
    for (std::size_t i = 0; i < a.size(); ++i) {
        check(a[i].tick == b[i].tick && a[i].end == b[i].end &&
              a[i].run == b[i].run && a[i].lufs == b[i].lufs, "trace point");
        check(a[i].run > 0 && (!i || a[i - 1].tick < a[i].tick), "point ordering");
    }
}

void gaps() {
    LoudnessTrace empty(0, 1);
    check(empty.momentary().empty() && empty.short_term().empty(), "empty selection");
    const Rows ticks{{1, 100, {}, -10}, {2, 201, -20, {}}, {3, 301, -10, -20},
                     {4, 402, -10, {}}, {5, 502, {}, -20}, {6, 603, -50, {}},
                     {7, 703, -50, -20}, {8, 804, -20, -10}};
    LoudnessTrace trace(ticks.size(), 1);
    for (const auto& row : ticks) trace.add(row);
    same(trace.momentary(), {{2, 201, 1, -20}, {3, 301, 1, -10},
                              {6, 603, 2, -50}, {8, 804, 2, -20}});
    // The third short-term run vanishes, and the fourth keeps its original ID.
    same(trace.short_term(), {{1, 100, 1, -10}, {3, 301, 2, -20}, {8, 804, 4, -10}});
    LoudnessTrace flat(20, 2);
    for (unsigned i = 1; i <= 20; ++i) flat.add({i, i * 4410, -30., {}});
    same(flat.momentary(), {{1, 4410, 1, -30}, {10, 44100, 1, -30},
                             {11, 48510, 1, -30}, {20, 88200, 1, -30}});
    check(flat.short_term().empty(), "all readings missing");
}

// Offline oracle. Assign runs on the raw grid, then scan each column using
// ceiling boundaries and select a sorted set of source indices.
Points oracle(const Rows& rows, unsigned columns, bool short_term) {
    const auto n = rows.size();
    const auto width = std::min<std::size_t>(n, columns);
    const auto level = [&](std::size_t i) {
        return short_term ? rows[i].short_term_lufs : rows[i].momentary_lufs;
    };
    std::vector<std::uint64_t> runs(n);
    std::uint64_t run = 0;
    for (std::size_t i = 0; i < n; ++i) {
        if (!level(i)) continue;
        if (!i || !level(i - 1)) ++run;
        runs[i] = run;
    }
    Points result;
    for (std::size_t c = 0; c < width; ++c) {
        const auto first = (c * n + width - 1) / width;
        const auto end = ((c + 1) * n + width - 1) / width;
        std::vector<std::size_t> hits;
        for (auto i = first; i < end; ++i) if (runs[i]) hits.push_back(i);
        if (hits.empty()) continue;
        const auto less = [&](auto a, auto b) { return *level(a) < *level(b); };
        const auto lo = *std::min_element(hits.begin(), hits.end(), less);
        const auto hi = *std::max_element(hits.begin(), hits.end(), less);
        const std::set<std::size_t> keep{hits.front(), lo, hi, hits.back()};
        for (auto i : keep) result.push_back({rows[i].tick, rows[i].end, runs[i], *level(i)});
    }
    return result;
}

void decimation() {
    std::mt19937 random(884);
    for (unsigned n : {1u, 2u, 9u, 40u, 487u, 8193u, 32771u}) {
        Rows rows;
        for (unsigned tick = 1; tick <= n; ++tick) {
            const auto end = std::numeric_limits<std::uint64_t>::max() - n + tick;
            LoudnessTick row{tick, end, {}, {}};
            if (random() % 9) row.momentary_lufs = -static_cast<double>(random() % 12);
            if (tick >= 30 && random() % 4 == 1) row.short_term_lufs = -static_cast<double>(random() % 7);
            rows.push_back(row);
        }
        for (unsigned width : {1u, 2u, 7u, 113u, 1152u, 16384u}) {
            LoudnessTrace trace(n, width);
            for (const auto& row : rows) trace.add(row);
            const auto a = trace.momentary(), b = trace.short_term();
            check(a.size() <= 4 * width && b.size() <= 4 * width, "display bound");
            same(a, oracle(rows, width, false));
            same(b, oracle(rows, width, true));
            same(a, trace.momentary());
        }
    }
}

void invalid() {
    reject<std::invalid_argument>([] { LoudnessTrace trace(0, 0); });
    reject<std::invalid_argument>([] { LoudnessTrace trace(4, 16385); });
    reject<std::invalid_argument>([] { LoudnessTrace trace(8388612, 1); });
    LoudnessTrace longest(8388611, 1);
    reject<std::logic_error>([&] { longest.momentary(); });
    LoudnessTrace trace(2, 2);
    reject<std::logic_error>([&] { trace.short_term(); });
    reject<std::invalid_argument>([&] { trace.add({2, 20, {}, {}}); });
    trace.add({1, 10, 0., -2.});
    reject<std::invalid_argument>([&] { trace.add({1, 10, {}, {}}); });
    const auto inf = std::numeric_limits<double>::infinity();
    reject<std::invalid_argument>([&] { trace.add({2, 20, inf, {}}); });
    reject<std::invalid_argument>([&] { trace.add({2, 20, {}, -inf}); });
    trace.add({2, 20, 0., -1.});
    same(trace.momentary(), {{1, 10, 1, 0.}, {2, 20, 1, 0.}});
    same(trace.short_term(), {{1, 10, 1, -2.}, {2, 20, 1, -1.}});
    reject<std::logic_error>([&] { trace.add({3, 30, {}, {}}); });
}
}  // namespace

int main() {
    gaps();
    decimation();
    invalid();
    std::cout << "loudness trace tests passed\n";
}
