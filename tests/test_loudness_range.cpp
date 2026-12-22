#include "loudness_range.hpp"

#include <algorithm>
#include <cmath>
#include <iostream>
#include <limits>
#include <random>
#include <stdexcept>

namespace {
using namespace sweepglass;
using Reading = std::optional<double>;

void check(bool ok, const char* what) {
    if (!ok) throw std::runtime_error(what);
}

void near(Reading actual, long double expected, const char* what) {
    check(actual && std::abs(*actual - expected) < 2e-12L, what);
}

template<class Error, class Fn> void reject(Fn op) {
    try { op(); } catch (const Error&) { return; }
    throw std::runtime_error("invalid loudness range operation accepted");
}

LoudnessRangeStats measure(const std::vector<Reading>& windows) {
    LoudnessRange meter(windows.size());
    for (auto window : windows) meter.add(window);
    return meter.finalize();
}

void boundaries() {
    for (const auto& v : {std::vector<Reading>{}, std::vector<Reading>{-80., {}, -70.01}}) {
        const auto s = measure(v);
        check(s.windows == v.size() && !s.absolute_windows && !s.gated_windows
              && !s.relative_gate_lufs && !s.effective_gate_lufs && !s.low_lufs
              && !s.high_lufs && !s.range_lu, "missing readings or silence");
    }

    const auto edge = measure({-70., std::nextafter(-70., -71.), {}, -90.});
    check(edge.windows == 4 && edge.absolute_windows == 1 && edge.gated_windows == 1
          && edge.relative_gate_lufs == -90 && edge.effective_gate_lufs == -70
          && edge.low_lufs == -70 && edge.high_lufs == -70 && edge.range_lu == 0,
          "inclusive absolute gate or singleton");

    // (1 + 100 * 0.0001)/101 = 0.01, so the relative gate is exactly -40.
    std::vector<Reading> levels(101, -40.);
    levels[3] = 0.;
    const auto equal = measure(levels);
    check(equal.relative_gate_lufs == -40 && equal.effective_gate_lufs == -40
          && equal.gated_windows == 101 && equal.range_lu == 0, "inclusive relative gate");
    levels[7] = std::nextafter(-40., -41.);
    const auto below = measure(levels);
    check(below.absolute_windows == 101 && below.gated_windows == 100
          && below.effective_gate_lufs == -40, "one ULP below the gate");

    const auto loud = measure({-40., -10.});
    near(loud.relative_gate_lufs, 10 * std::log10((.1L + .0001L) / 2) - 20, "linear mean gate");
    check(loud.gated_windows == 1 && loud.low_lufs == -10 && loud.high_lufs == -10
          && loud.range_lu == 0, "one survivor after relative gate");
    const auto huge = measure({5000., 5000.});
    check(huge.relative_gate_lufs == 4980 && huge.range_lu == 0, "power overflow in level conversion");
}

void percentiles() {
    const auto two = measure({-35., -45.});
    check(two.low_lufs == -44. && two.high_lufs == -35.5 && two.range_lu == 8.5,
          "two-window linear interpolation");
    const auto four = measure({-35., -42., -31., -40.});
    near(four.low_lufs, -41.4L, "10th percentile");
    near(four.high_lufs, -31.6L, "95th percentile");
    near(four.range_lu, 9.8L, "range in LU");

    std::vector<Reading> levels{-70., -69., std::nullopt};
    for (int i = 0; i < 21; ++i) levels.emplace_back(-30 - i);
    const auto grid = measure(levels);
    check(grid.windows == 24 && grid.absolute_windows == 23 && grid.gated_windows == 21
          && grid.low_lufs == -48 && grid.high_lufs == -31 && grid.range_lu == 17,
          "integer percentile ranks in the gated suffix");
}

void randomized() {
    // Independent absolute linear powers, followed by a separate survivor
    // vector and floating-point fractional ranks.
    std::mt19937 gen(3108);
    for (unsigned n = 5; n <= 130; ++n) {
        LoudnessRange meter(n);
        std::vector<double> kept;
        long double power = 0;
        for (unsigned i = 0; i < n; ++i) {
            const double x = i ? static_cast<int>(gen() % 10301) / 100. - 100 : -27.;
            if (i && i % 7 == 0) { meter.add({}); continue; }
            meter.add(x);
            if (x < -70) continue;
            kept.push_back(x);
            power += std::pow(10.0L, (x + .691L) / 10);
        }
        const auto s = meter.finalize();
        check(s.windows == n && s.absolute_windows == kept.size(), "absolute count");
        const auto relative = 10 * std::log10(power / kept.size()) - .691L - 20;
        const auto gate = std::max(relative, -70.L);
        near(s.relative_gate_lufs, relative, "relative gate");
        near(s.effective_gate_lufs, gate, "clamped effective gate");
        std::vector<double> gated;
        for (double x : kept) if (x >= gate) gated.push_back(x);
        std::sort(gated.begin(), gated.end());
        check(s.gated_windows == gated.size(), "gated count");
        const auto at = [&](long double p) {
            const auto rank = p * (gated.size() - 1);
            const auto low = static_cast<std::size_t>(std::floor(rank));
            const auto high = static_cast<std::size_t>(std::ceil(rank));
            const auto fraction = rank - low;
            return gated.at(low) * (1 - fraction) + gated.at(high) * fraction;
        };
        near(s.low_lufs, at(.10L), "random low percentile");
        near(s.high_lufs, at(.95L), "random high percentile");
        near(s.range_lu, at(.95L) - at(.10L), "random range");
    }
}

void invalid() {
    static_assert(LoudnessRange::max_windows == 838859);
    LoudnessRange largest(LoudnessRange::max_windows);
    reject<std::length_error>([] { LoudnessRange excess(838860); });
    reject<std::length_error>([] { LoudnessRange excess(std::numeric_limits<std::uint64_t>::max()); });
    LoudnessRange meter(1);
    reject<std::logic_error>([&] { meter.finalize(); });
    const auto inf = std::numeric_limits<double>::infinity();
    for (double bad : {inf, -inf, std::numeric_limits<double>::quiet_NaN()}) {
        reject<std::invalid_argument>([&] { meter.add(bad); });
    }
    meter.add(-30.);
    reject<std::logic_error>([&] { meter.add({}); });
    check(meter.finalize().low_lufs == -30, "invalid input consumed window");
    reject<std::logic_error>([&] { meter.finalize(); });
    reject<std::logic_error>([&] { meter.add(-20.); });
}
}  // namespace

int main() {
    boundaries();
    percentiles();
    randomized();
    invalid();
    std::cout << "loudness range tests passed\n";
}
