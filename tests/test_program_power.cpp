#include "program_power.hpp"

#include <array>
#include <cmath>
#include <iostream>
#include <limits>
#include <random>
#include <stdexcept>
#include <vector>

namespace {
using namespace sweepglass;

void check(bool ok, const char* message) {
    if (!ok) throw std::runtime_error(message);
}

template<class Fn> void reject(Fn op) {
    try { op(); } catch (const std::invalid_argument&) { return; }
    throw std::runtime_error("invalid program power configuration accepted");
}

void near(long double actual, long double expected, const char* message) {
    check(std::abs(actual - expected) <= 3e-15L * expected, message);
}

void polarity_and_scale() {
    ProgramPower mono(48000, {1});
    ProgramPower pair(48000, {1, 1});
    ProgramPower surround(48000, {1.41});
    ProgramPower half(48000, {1});
    KWeighting filter(48000);
    for (unsigned i = 0; i < 4096; ++i) {
        const double x = i == 0 ? 1. : std::sin(.17 * i);
        const double opposing[]{x, -x};
        const double quieter = x / 2;
        const long double y = filter.filter(x);
        const long double p = y * y;
        check(mono.energy(&x) == p, "mono equality");
        near(pair.energy(opposing), 2 * p, "opposite polarities add energy");
        near(surround.energy(&x), 1.41L * p, "weight must multiply power");
        near(half.energy(&quieter), p / 4, "amplitude squared");
    }
}

void changing_channels() {
    // Filter each stored channel independently, then sum its power. Excluded
    // LFE carries full-scale pulses while the other channels change over time.
    const std::vector<double> weights{1, 1, 1, 0, 1.41, 1.41};
    std::mt19937 rng(8871);
    for (const auto rate : {8000u, 44100u, 384000u}) {
        ProgramPower meter(rate, weights);
        std::vector<KWeighting> filters(weights.size(), KWeighting(rate));
        std::array<double, 6> frame{};
        for (unsigned i = 0; i < 2048; ++i) {
            long double expected = 0;
            for (std::size_t c = 0; c < frame.size(); ++c) {
                frame[c] = c == 3 ? (i % 2 ? -1. : 1.) :
                    (i < 32 + c * 8 ? 0. : (static_cast<int>(rng() % 2049) - 1024) / 1024.);
                const long double sample = filters[c].filter(frame[c]);
                expected += weights[c] * sample * sample;
            }
            near(meter.energy(frame.data()), expected, "independent channel histories and LFE");
        }
    }
}

void sparse() {
    constexpr std::size_t a = 7, b = 65534;
    std::vector<double> weights(b + 1);
    weights[a] = .25;
    weights[b] = 2;
    ProgramPower meter(96000, weights);
    weights.assign(b + 1, 0);  // The meter owns its active mapping.
    std::vector<double> frame(b + 1, .75);
    KWeighting first(96000), last(96000);
    for (unsigned i = 0; i < 128; ++i) {
        frame[a] = std::sin(.075 * i);
        frame[b] = std::cos(.17 * i);
        const long double left = first.filter(frame[a]);
        const long double right = last.filter(frame[b]);
        near(meter.energy(frame.data()), .25L * left * left + 2 * right * right, "sparse channel indices");
    }
    // A sentinel in an excluded slot verifies that it never enters a filter.
    ProgramPower excluded(48000, {0., 1., -0.});
    const double silence[]{std::numeric_limits<double>::quiet_NaN(), -0., 1.};
    check(excluded.energy(silence) == 0, "zero-weight channel was accessed");
    if (std::numeric_limits<long double>::min_exponent < -1250) {
        ProgramPower tiny(48000, {1});
        const double x = 0x1p-620;
        check(tiny.energy(&x) > 0, "sample squared before long-double promotion");
    }
}

void validation() {
    reject([] { ProgramPower meter(48000, {}); });
    reject([] { ProgramPower meter(48000, {0, -0.}); });
    reject([] { ProgramPower meter(7999, {1}); });
    reject([] { ProgramPower meter(384001, {1}); });
    for (double bad : {-0.1, std::nextafter(2., 3.), std::numeric_limits<double>::infinity(),
                       std::numeric_limits<double>::quiet_NaN()}) {
        reject([&] { ProgramPower meter(48000, {1., bad}); });
    }
    ProgramPower meter(48000, {1});
    reject([&] { meter.energy(nullptr); });
}
}  // namespace

int main() {
    polarity_and_scale();
    changing_channels();
    sparse();
    validation();
    std::cout << "multichannel program power tests passed\n";
}
