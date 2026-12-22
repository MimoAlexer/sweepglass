#include "comparison_meter.hpp"
#include "frame_comparison.hpp"

#include <algorithm>
#include <cmath>
#include <iostream>
#include <limits>
#include <random>
#include <stdexcept>
#include <tuple>
#include <vector>

namespace {
using namespace sweepglass;
using Samples = std::vector<double>;
constexpr double tiny = std::numeric_limits<double>::denorm_min();

void check(bool ok, const char* what) {
    if (!ok) throw std::runtime_error(what);
}

template<class Error, class Fn> void reject(Fn op) {
    try { op(); } catch (const Error&) { return; }
    throw std::runtime_error("invalid comparison meter operation accepted");
}

auto fields(const ComparisonStats& s) {
    return std::tie(s.samples, s.changed_samples, s.exceeded_samples, s.peak_offset,
                    s.first_exceeded_offset, s.last_exceeded_offset, s.reference_rms,
                    s.input_rms, s.difference_rms, s.difference_peak, s.difference_mean,
                    s.difference_mae, s.level_change_db, s.signal_error_db, s.correlation);
}

void ratio(std::optional<double> a, std::optional<double> b, const char* what) {
    check(a.has_value() == b.has_value() && (!a || std::abs(*a - *b) < 2e-12), what);
}

ComparisonStats measure(const Samples& r, const Samples& x, double limit) {
    ComparisonMeter meter(limit);
    meter.write(r.data(), x.data(), r.size());
    return meter.result();
}

void compare(const Samples& r, const Samples& x, double limit) {
    const auto all = measure(r, x, limit);
    ComparisonMeter split(limit);
    std::mt19937 rng(7121);
    for (std::size_t i = 0; i < r.size();) {
        const auto n = std::min<std::size_t>(r.size() - i, 1 + rng() % 73);
        split.write(r.data() + i, x.data() + i, n);
        i += n;
        check(split.result().samples == i, "snapshot sample count");
        split.write(nullptr, nullptr, 0);
    }
    check(fields(all) == fields(split.result()), "segmentation changed results");
    check(fields(all) == fields(split.result()), "snapshot changed state");

    const auto frame = compare_frame(r, x, r.size());
    auto rms = [](double a, double b) { return std::abs(a - b) <= 2e-13 * b; };
    check(rms(all.reference_rms, frame.reference_rms) && rms(all.input_rms, frame.input_rms)
          && rms(all.difference_rms, frame.difference_rms), "frame RMS mismatch");
    check(all.difference_peak == frame.difference_peak, "frame peak mismatch");
    ratio(all.correlation, frame.correlation, "Pearson mismatch");
    ratio(all.signal_error_db, frame.signal_error_db, "signal/error mismatch");
    ratio(all.level_change_db, frame.level_change_db, "level mismatch");
}

void limits() {
    const Samples r{0., 0., tiny, -tiny, 0., tiny, 1., -tiny, -0.};
    const Samples x{0., 1., 1., 1., -1., -1., 0., 1., 0.};
    // At offsets 2 and 3 the magnitudes straddle 1 by exactly one minimum
    // subnormal. Both round to 1 even in extended precision.
    const auto s = measure(r, x, 1.);
    check(s.samples == 9 && s.changed_samples == 7 && s.exceeded_samples == 3,
          "exact threshold versus rounded differences");
    check(s.peak_offset == 3 && s.difference_peak == 1.
          && s.first_exceeded_offset == 3 && s.last_exceeded_offset == 7,
          "earliest true peak and inclusive exceedance offsets");
    const auto t = measure(x, r, 1.);
    check(t.peak_offset == s.peak_offset && t.exceeded_samples == 3
          && t.difference_mean == -s.difference_mean, "reversing operands");
    const auto sub = measure({-2 * tiny, 0.}, {1., -1.}, 1.);
    check(sub.difference_mean == tiny && sub.first_exceeded_offset == 0
          && sub.last_exceeded_offset == 0, "retain subtraction remainder in mean");
    const auto edge = measure({1., -1., .5, 0.}, {-1., 1., 0., 0.}, 2.);
    check(edge.changed_samples == 3 && !edge.exceeded_samples && !edge.first_exceeded_offset
          && !edge.last_exceeded_offset && edge.peak_offset == 0 && edge.difference_peak == 2,
          "maximum threshold and earliest tie");
    check(edge.difference_mean == -.125 && edge.difference_mae == 1.125, "unclipped error moments");
    const auto zero = measure({0., 0., -0., tiny}, {-0., tiny, 0., -tiny}, 0.);
    check(zero.changed_samples == 2 && zero.exceeded_samples == 2
          && zero.first_exceeded_offset == 1 && zero.last_exceeded_offset == 3
          && zero.peak_offset == 3, "strict zero threshold");
}

void levels() {
    const auto id = measure({.25, -.25}, {.25, -.25}, 0.);
    check(!id.changed_samples && !id.peak_offset && id.level_change_db == 0 && !id.signal_error_db
          && !id.difference_peak && !id.difference_mae && !id.difference_mean, "identity");
    const auto silent = measure({-0., 0.}, {0., -0.}, 0.);
    check(!silent.changed_samples && !silent.correlation && !silent.signal_error_db
          && !silent.level_change_db && !std::signbit(silent.difference_peak), "signed zero");
    const auto muted = measure({.25, -.5}, {0, 0}, .125);
    check(!muted.correlation && !muted.level_change_db && muted.signal_error_db == 0, "mute");
    compare({.3}, {-.27}, .5);
    compare({0., 0., 0., tiny}, {0., 0., 0., 2 * tiny}, 0.);
    compare({tiny, -tiny}, {1., -1.}, 1.);
    compare({1., -1.}, {tiny, -tiny}, 1.);
    compare({tiny, -tiny, 0x1p-900, .25, .125, 1., -1.},
            {0., tiny, -tiny, 0x1p-750, -.125, -.25, .5}, .25);
    constexpr std::size_t n = 65536;
    Samples r(n, .75), x(n, .75);
    r.back() = std::nextafter(.75, 1.);
    x.back() = std::nextafter(.75, 0.);
    compare(r, x, 0.);
    compare(r, Samples(n, .3), .2);
    const auto s = measure(r, x, 0.);
    check(s.difference_rms == 0x1p-60 && s.difference_mae == 0x1p-68
          && s.difference_mean == -0x1p-68 && s.peak_offset == n - 1, "single tiny DC excursion");
    check(std::abs(s.correlation.value() + 1) < 1e-14, "inverse tiny DC excursion");
}

void independent() {
    std::mt19937 rng(2425);
    for (double step : {0x1p-10, 0x1p-55, 0x1p-930}) {
        const double dc = step == 0x1p-55 ? .125 : 0.;
        constexpr std::size_t n = 4096;
        Samples r(n), x(n);
        std::uint64_t changed = 0, exceeded = 0;
        std::size_t first = n, last = 0, peak_index = 0;
        int sum = 0, absolute = 0, peak = 0;
        for (std::size_t i = 0; i < n; ++i) {
            const int a = static_cast<int>(rng() % 2049) - 1024;
            const int b = i % 5 ? static_cast<int>(rng() % 2049) - 1024 : a;
            r[i] = dc + a * step;
            x[i] = dc + b * step;
            const auto d = std::abs(b - a);
            sum += b - a;
            absolute += d;
            if (d) ++changed;
            if (d > peak) { peak = d; peak_index = i; }
            if (d > 512) {
                if (!exceeded) first = i;
                last = i;
                ++exceeded;
            }
        }
        const auto s = measure(r, x, 512 * step);
        check(s.changed_samples == changed && s.exceeded_samples == exceeded
              && s.first_exceeded_offset == first && s.last_exceeded_offset == last,
              "integer threshold oracle");
        check(s.difference_mean == sum * step / n && s.difference_mae == absolute * step / n
              && s.difference_peak == peak * step && s.peak_offset == peak_index, "integer moments");
        compare(r, x, 512 * step);
    }
}

void errors() {
    const auto nan = std::numeric_limits<double>::quiet_NaN();
    const auto inf = std::numeric_limits<double>::infinity();
    for (double limit : {-tiny, std::nextafter(2., 3.), inf, nan}) {
        reject<std::invalid_argument>([&] { ComparisonMeter bad(limit); });
    }
    ComparisonMeter meter(0.);
    meter.write(nullptr, nullptr, 0);
    check(fields(meter.result()) == fields(ComparisonStats{}), "empty meter");
    const double r[]{0., .5}, x[]{-.25, .5};
    meter.write(r, x, 2);
    const auto before = meter.result();
    reject<std::invalid_argument>([&] { meter.write(nullptr, x, 1); });
    reject<std::invalid_argument>([&] { meter.write(r, nullptr, 1); });
    reject<std::overflow_error>([&] { meter.write(r, x, std::numeric_limits<std::size_t>::max()); });
    for (double bad : {nan, inf, std::nextafter(1., 2.), -1.1}) {
        const double y[]{1., bad};
        reject<std::invalid_argument>([&] { meter.write(y, x, 2); });
        reject<std::invalid_argument>([&] { meter.write(r, y, 2); });
    }
    check(fields(before) == fields(meter.result()), "invalid block changed state");
}
}  // namespace

int main() {
    limits();
    levels();
    independent();
    errors();
    std::cout << "streaming comparison meter tests passed\n";
}
