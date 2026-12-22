#include "true_peak.hpp"

#include <algorithm>
#include <array>
#include <cmath>
#include <iostream>
#include <limits>
#include <random>
#include <stdexcept>
#include <vector>

namespace {
using namespace sweepglass;
using Samples = std::vector<double>;
const long double pi = std::acos(-1.0L);

void check(bool ok, const char* message) {
    if (!ok) throw std::runtime_error(message);
}

template<class Error, class Fn> void reject(Fn op) {
    try { op(); } catch (const Error&) { return; }
    throw std::runtime_error("invalid true peak operation accepted");
}

TruePeakStats measure(const Samples& samples) {
    TruePeakMeter meter;
    for (double x : samples) meter.add(x);
    return meter.finalize();
}

// Independent direct 32-tap convolution. Build each phase separately and
// fetch every sample by its clamped absolute index, without the ring.
using Table = std::array<std::array<long double, 32>, 3>;
Table coefficients() {
    Table taps{};
    for (unsigned q = 1; q <= 3; ++q) {
        long double sum = 0;
        auto& phase = taps[q - 1];
        for (int k = -15; k <= 16; ++k) {
            const auto x = pi * (k - q / 4.L);
            const auto window = .42L + .5L * std::cos(x / 16) + .08L * std::cos(2 * x / 16);
            const auto value = window * std::sin(x) / x;
            phase[static_cast<unsigned>(k + 15)] = value;
            sum += value;
        }
        for (auto& t : phase) t /= sum;
    }
    return taps;
}

long double compare(const Samples& x) {
    static const auto taps = coefficients();
    const auto actual = measure(x);
    long double peak = 0;
    double sample = 0;
    std::size_t index = 0, sample_index = 0;
    unsigned quarter = 0;
    for (std::size_t i = 0; i < x.size(); ++i) {
        if (std::abs(x[i]) > sample) {
            sample = std::abs(x[i]);
            sample_index = i;
        }
        const unsigned phases = i + 1 < x.size() ? 4 : 1;
        for (unsigned q = 0; q < phases; ++q) {
            long double value = x[i];
            if (q) {
                value = 0;
                for (int k = -15; k <= 16; ++k) {
                    const auto j = std::clamp(static_cast<int>(i) + k, 0, static_cast<int>(x.size()) - 1);
                    value += taps[q - 1][static_cast<unsigned>(k + 15)] * x[static_cast<unsigned>(j)];
                }
            }
            if (std::abs(value) > peak) {
                peak = std::abs(value);
                index = i;
                quarter = q;
            }
        }
    }
    check(actual.samples == x.size() && actual.sample_peak_index == sample_index
          && actual.sample_peak == sample, "stored sample peak changed");
    check(actual.true_peak >= actual.sample_peak && actual.true_peak_index == index
          && actual.quarter == quarter, "direct convolution grid location");
    const long double error = std::abs(actual.true_peak - peak);
    check(error < 4e-15L, "direct convolution magnitude");
    return error;
}

void edges() {
    for (double level : {0., -0., -.3, .625, -1., 1., std::numeric_limits<double>::denorm_min()}) {
        for (unsigned n : {1u, 2u, 15u, 16u, 17u, 33u, 129u}) {
            const auto s = measure(Samples(n, level));
            check(s.samples == n && s.sample_peak == std::abs(level) && s.true_peak == s.sample_peak
                  && s.true_peak_index == 0 && s.sample_peak_index == 0 && !s.quarter,
                  "constant value or earliest tie changed");
        }
    }
    const auto jump = measure({-1., 1.});
    check(jump.true_peak == 1 && jump.true_peak_index == 0 && jump.quarter == 0,
          "interpolation beyond selection");
    for (const Samples& x : {Samples{-1., 1., 1.}, Samples{1., 1., -1.}}) {
        compare(x);
        check(measure(x).true_peak > 1, "held-end overshoot clipped");
    }

    Samples tied(96);
    tied[21] = tied[22] = .85;
    tied[70] = tied[71] = -.85;
    const auto pair = measure(tied);
    check(pair.sample_peak_index == 21 && pair.true_peak_index == 21 && pair.quarter == 2,
          "earliest duplicate intersample maximum");
    tied[22] = tied[71] = 0;
    const auto isolated = measure(tied);
    check(isolated.true_peak == .85 && isolated.true_peak_index == 21 && !isolated.quarter,
          "exact impulse sample");
}

void sinusoids() {
    // A tapered 12 kHz tone at 48 kHz. Locate a unique maximum at each
    // possible quarter, without a discontinuity at the selection edges.
    for (unsigned q = 0; q < 4; ++q) {
        Samples x(257);
        for (std::size_t i = 0; i < x.size(); ++i) {
            const auto t = i - 128.0L - q / 4.0L;
            x[i] = static_cast<double>(-.8L * std::cos(pi * t / 2) * std::exp(-t * t / 1296));
        }
        compare(x);
        const auto s = measure(x);
        check(s.true_peak_index == 128 && s.quarter == q, "tone quarter position");
        check(std::abs(s.true_peak - .8) < .0002, "tone amplitude");
        if (q == 2) check(s.true_peak > 1.4 * s.sample_peak, "hidden intersample peak");
    }
}

void invalid() {
    TruePeakMeter meter;
    reject<std::logic_error>([&] { meter.finalize(); });
    meter.add(-.25);
    const auto inf = std::numeric_limits<double>::infinity();
    for (double bad : {inf, -inf, std::numeric_limits<double>::quiet_NaN()}) {
        reject<std::invalid_argument>([&] { meter.add(bad); });
    }
    const auto s = meter.finalize();
    check(s.samples == 1 && s.true_peak == .25, "invalid input changed state");
    reject<std::logic_error>([&] { meter.finalize(); });
    reject<std::logic_error>([&] { meter.add(0.); });
}
}  // namespace

int main() {
    edges();
    sinusoids();
    invalid();
    std::mt19937 rng(481);
    long double worst = 0;
    for (unsigned n = 1; n <= 192; ++n) {
        Samples x(n);
        for (auto& value : x) value = static_cast<double>(rng()) / 2147483648. - 1.;
        worst = std::max(worst, compare(x));
    }
    std::cout << "true peak tests passed, maximum random error " << worst << '\n';
}
