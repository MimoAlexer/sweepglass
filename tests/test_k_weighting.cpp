#include "k_weighting.hpp"

#include <algorithm>
#include <array>
#include <cmath>
#include <complex>
#include <iostream>
#include <limits>
#include <random>
#include <stdexcept>

namespace {
using sweepglass::KWeighting;
using Complex = std::complex<long double>;
const auto pi = std::acos(-1.0L);

void check(bool ok, const char* message) {
    if (!ok) throw std::runtime_error(message);
}

template<class Fn> void reject(Fn op) {
    try { op(); } catch (const std::invalid_argument&) { return; }
    throw std::runtime_error("invalid K-weighting parameter accepted");
}

// Direct form I, fixed 48 kHz coefficients and ordinary cascaded sections.
struct Section {
    long double b0, b1, b2, a1, a2;
    long double x1 = 0, x2 = 0, y1 = 0, y2 = 0;

    long double apply(long double x) {
        const auto y = b0*x + b1*x1 + b2*x2 - a1*y1 - a2*y2;
        x2 = x1; x1 = x;
        y2 = y1; y1 = y;
        return y;
    }
};

long double fixed_coefficients() {
    Section shelf{1.53512485958697L, -2.69169618940638L, 1.19839281085285L,
                  -1.69065929318241L, .73248077421585L};
    Section highpass{1, -2, 1, -1.99004745483398L, .99007225036621L};
    KWeighting filter(48000);
    std::mt19937 rng(714);
    long double worst = 0;
    for (unsigned i = 0; i < 16384; ++i) {
        const double x = i < 2048 ? (i == 0 ? 1. : 0.) : (static_cast<int>(rng() % 2049) - 1024) / 1024.;
        const double actual = filter.filter(x);
        if (!i) check(actual > 1.5, "weighted sample clipped");
        const auto expected = highpass.apply(shelf.apply(x));
        worst = std::max(worst, std::abs(actual - expected));
    }
    check(worst < 2e-11L, "48 kHz fixed coefficient reference");
    return worst;
}

// Evaluate the continuous prototypes at the bilinear-mapped frequency.
// The unscaled [1,-2,1] numerator raises the high-pass Nyquist gain by a0.
Complex analytic(unsigned rate, long double hz) {
    const auto k = std::tan(pi * hz / rate);
    const auto s0 = std::tan(pi * 1681.974450955533L / rate);
    const auto h0 = std::tan(pi * 38.13547087602444L / rate);
    const Complex s{0, k / s0}, h{0, k / h0};
    const auto high = std::pow(10.0L, 3.999843853973347L / 20);
    const auto middle = std::pow(high, .4996667741545416L);
    constexpr auto qs = .7071752369554196L, qh = .5003270373238773L;
    const auto shelf = (1.0L + middle * s / qs + high * s * s) / (1.0L + s / qs + s * s);
    const auto hp = (1 + h0 / qh + h0 * h0) * h * h / (1.0L + h / qh + h * h);
    return shelf * hp;
}

long double response(unsigned rate) {
    KWeighting impulse(rate), dc(rate);
    const std::array<long double, 7> hz{0, 12, 38.13547L, 1000, 1681.97445L, 3000, .47L * rate};
    std::array<Complex, hz.size()> sums{}, rotor{}, z{};
    for (std::size_t j = 0; j < hz.size(); ++j) {
        rotor[j] = std::polar(1.0L, -2 * pi * hz[j] / rate);
        z[j] = 1;
    }
    double tail = 0;
    for (unsigned i = 0; i < rate / 4; ++i) {
        const long double y = impulse.filter(i ? 0 : 1);
        tail = dc.filter(-1.);
        check(std::isfinite(y) && std::isfinite(tail) && std::abs(tail) < 3, "unstable filter");
        for (std::size_t j = 0; j < hz.size(); ++j) {
            sums[j] += y * z[j];
            z[j] *= rotor[j];
        }
    }
    check(std::abs(tail) < 1e-14, "DC rejection");
    long double worst = 0;
    for (std::size_t j = 0; j < hz.size(); ++j) {
        worst = std::max(worst, std::abs(sums[j] - analytic(rate, hz[j])));
    }
    check(worst < 2e-11L, "analytic complex transfer function");
    return worst;
}

void invalid() {
    for (unsigned rate : {0u, 7999u, 384001u, std::numeric_limits<unsigned>::max()}) {
        reject([&] { KWeighting bad(rate); });
    }
    KWeighting test(44100), reference(44100);
    check(test.filter(0) == 0 && test.filter(1) == reference.filter(1), "initial rest");
    for (double bad : {-1.1, std::nextafter(1., 2.), std::numeric_limits<double>::infinity(),
                       std::numeric_limits<double>::quiet_NaN()}) {
        reject([&] { test.filter(bad); });
    }
    check(test.filter(-1.) == reference.filter(-1.), "invalid input changed filter state");
}
}  // namespace

int main() {
    invalid();
    const auto samples = fixed_coefficients();
    long double worst = 0;
    for (unsigned rate : {8000u, 11025u, 12347u, 32000u, 44100u, 48000u, 96000u, 192000u, 384000u}) {
        worst = std::max(worst, response(rate));
    }
    std::cout << "K-weighting passed, maximum sample error " << samples
              << ", maximum transfer error " << worst << '\n';
}
