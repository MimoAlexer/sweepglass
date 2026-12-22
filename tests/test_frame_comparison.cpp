#include "frame_comparison.hpp"

#include <algorithm>
#include <cmath>
#include <iostream>
#include <limits>
#include <random>
#include <stdexcept>
#include <vector>

namespace {
using sweepglass::compare_frame;
using Samples = std::vector<double>;

void check(bool ok, const char* message) {
    if (!ok) throw std::runtime_error(message);
}

void near(double actual, long double expected, const char* message) {
    check(std::abs(actual - expected) <= 2e-13L * std::max(1.0L, std::abs(expected)), message);
}

template<class Fn> void reject(Fn op) {
    try { op(); } catch (const std::invalid_argument&) { return; }
    throw std::runtime_error("invalid frame accepted");
}

void basics() {
    const Samples x{0., 1., -1., 0.};
    const auto same = compare_frame(x, x, 4);
    near(same.reference_rms, std::sqrt(.5), "RMS denominator");
    check(same.input_rms == same.reference_rms && !same.difference_rms && !same.difference_peak
          && same.peak_offset == 0 && same.level_change_db == 0 && !same.signal_error_db,
          "identity error or ratios");
    near(same.correlation.value(), 1, "identity correlation");

    const auto opposite = compare_frame(x, {0., -1., 1., 0.}, 4);
    check(opposite.difference_peak == 2 && opposite.peak_offset == 1, "unclipped earliest peak");
    near(opposite.difference_rms, std::sqrt(2.), "full inverted RMS");
    near(opposite.signal_error_db.value(), -20 * std::log10(2.), "polarity rejection");
    near(opposite.correlation.value(), -1, "inversion correlation");

    const auto half = compare_frame(x, {0., .5, -.5, 0.}, 4);
    near(half.level_change_db.value(), -20 * std::log10(2.), "half level");
    near(half.signal_error_db.value(), 20 * std::log10(2.), "half signal to error");
    const auto orthogonal = compare_frame(x, {1., 0., 0., -1.}, 4);
    check(orthogonal.correlation == 0, "orthogonal channels");
    const auto shifted = compare_frame({.25, .5, .75}, {0., .25, .5}, 3);
    near(shifted.correlation.value(), 1., "remove means for Pearson");
    check(shifted.difference_rms == .25, "retain DC in RMS");

    const Samples zero{-0., 0., -0., 0.};
    const auto muted = compare_frame(x, zero, 4);
    check(!muted.level_change_db && muted.signal_error_db == 0 && !muted.correlation, "muted input");
    const auto source = compare_frame(zero, x, 4);
    check(!source.level_change_db && !source.signal_error_db && !source.correlation, "silent reference");
    const auto silent = compare_frame(zero, Samples(4), 4);
    check(!silent.level_change_db && !silent.signal_error_db && !silent.correlation
          && !std::signbit(silent.reference_rms) && !std::signbit(silent.input_rms)
          && !std::signbit(silent.difference_peak) && !std::signbit(silent.difference_rms),
          "signed zero");
}

void precision() {
    constexpr std::size_t n = 65536;
    Samples r(n, .75), x = r;
    const double unit = std::nextafter(.75, 1.) - .75;
    r.back() += unit;
    x.back() -= unit;
    const auto small = compare_frame(r, x, n);
    check(small.peak_offset == n - 1 && small.difference_peak == 2 * unit
          && small.difference_rms == unit / 128, "one-ULP excursions under DC");
    near(small.correlation.value(), -1, "tiny opposing AC excursions");
    near(small.signal_error_db.value(), 20 * std::log10(96 / unit), "tiny residual dB");
    check(!compare_frame(r, Samples(n, .3), n).correlation, "constant non-binary level");

    const double u = std::numeric_limits<double>::denorm_min();
    const Samples tiny{u, -u}, big{1., -1.};
    const auto low = compare_frame(tiny, big, 2);
    check(low.reference_rms == u && low.input_rms == 1., "smallest nonzero samples");
    near(low.correlation.value(), 1, "tiny-to-loud correlation");
    near(low.level_change_db.value(), 20 * 1074 * std::log10(2.), "unbounded gain");
    near(low.signal_error_db.value(), -20 * 1074 * std::log10(2.), "tiny reference dB");
    const auto faint = compare_frame(tiny, {-u, u}, 2);
    check(faint.difference_rms == 2 * u && faint.difference_peak == 2 * u, "subnormal error");
    near(faint.correlation.value(), -1, "subnormal inversion");
    near(faint.signal_error_db.value(), -20 * std::log10(2.), "subnormal relative level");

    // One nonzero sample has positive energy even when the rounded RMS is zero.
    const auto sparse = compare_frame({u, 0, 0, 0, 0}, {2 * u, 0, 0, 0, 0}, 5);
    near(sparse.level_change_db.value(), 20 * std::log10(2.), "subnormal sparse level");
    check(sparse.signal_error_db == 0, "subnormal sparse residual");
}

void independent() {
    std::mt19937 rng(955);
    for (std::size_t n = 3; n <= 96; ++n) {
        std::vector<int> a(n), b(n);
        long double aa = 0, bb = 0, dd = 0, xx = 0, yy = 0, xy = 0;
        int peak = 0;
        std::size_t offset = 0;
        for (std::size_t i = 0; i < n; ++i) {
            a[i] = static_cast<int>(rng() % 1025) - 512;
            b[i] = static_cast<int>(rng() % 1025) - 512;
            const int d = b[i] - a[i];
            if (std::abs(d) > peak) { peak = std::abs(d); offset = i; }
            aa += a[i] * a[i];
            bb += b[i] * b[i];
            dd += d * d;
            // All-pairs integer differences remove DC independently of the
            // translated-mean implementation. Common factors cancel in r.
            for (std::size_t j = 0; j < i; ++j) {
                const int x = a[i] - a[j], y = b[i] - b[j];
                xx += x * x;
                yy += y * y;
                xy += x * y;
            }
        }
        for (const auto scale : {0x1p-9, 0x1p-900}) {
            Samples r(n), x(n);
            for (std::size_t i = 0; i < n; ++i) {
                r[i] = scale * a[i];
                x[i] = scale * b[i];
            }
            const auto result = compare_frame(r, x, n);
            near(result.reference_rms / scale, std::sqrt(aa / n), "reference levels");
            near(result.input_rms / scale, std::sqrt(bb / n), "input levels");
            near(result.difference_rms / scale, std::sqrt(dd / n), "error levels");
            near(result.correlation.value(), xy / std::sqrt(xx * yy), "all-pairs Pearson");
            near(result.level_change_db.value(), 10 * std::log10(bb / aa), "reference change");
            near(result.signal_error_db.value(), 10 * std::log10(aa / dd), "reference error");
            check(result.peak_offset == offset && result.difference_peak == peak * scale, "peak");
        }
    }
}

void boundaries() {
    const double nan = std::numeric_limits<double>::quiet_NaN();
    const double outside = std::nextafter(1., 2.);
    const auto empty = compare_frame({}, {}, 0);
    check(!empty.input_rms && !empty.difference_peak && !empty.correlation
          && !empty.level_change_db && !empty.signal_error_db, "empty frame");
    const auto single = compare_frame({.25, nan}, {-.5, outside, nan}, 1);
    check(single.difference_peak == .75 && single.difference_rms == .75
          && single.peak_offset == 0 && !single.correlation, "ignore unequal padding");
    reject([] { compare_frame({}, {0}, 1); });
    reject([] { compare_frame({0}, {}, 1); });
    for (double bad : {outside, -outside, nan, std::numeric_limits<double>::infinity()}) {
        reject([&] { compare_frame({bad}, {1.}, 1); });
        reject([&] { compare_frame({1.}, {bad}, 1); });
    }
}
}  // namespace

int main() {
    basics();
    precision();
    independent();
    boundaries();
    std::cout << "frame comparison tests passed\n";
}
