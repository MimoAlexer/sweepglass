#include "mfcc.hpp"

#include <algorithm>
#include <cmath>
#include <iostream>
#include <limits>
#include <random>
#include <stdexcept>

namespace {
using sweepglass::Mfcc;
using Powers = std::vector<long double>;
const auto pi = std::acos(-1.0L);

void check(bool pass, const char* what) {
    if (!pass) throw std::runtime_error(what);
}

void near(long double actual, long double expected, const char* what) {
    check(std::abs(actual - expected) < 2e-12L * std::max(1.L, std::abs(expected)), what);
}

template<class Fn> void reject(Fn op) {
    try { op(); } catch (const std::invalid_argument&) { return; }
    throw std::runtime_error("invalid MFCC operation accepted");
}

void directed() {
    Mfcc one(1, 1, -240.);
    near(one.analyze({0}).at(0), -24 * std::log(10.L), "single floored band");
    near(one.analyze({2}).at(0), std::log(2.L), "natural logarithm");
    Mfcc pair(2, 2, -20.);
    const auto& a = pair.analyze({.001L, 1.L});
    const auto expected = -std::sqrt(2.L) * std::log(10.L);
    near(a[0], expected, "dB power floor");
    near(a[1], expected, "DCT-II sign or scale");
    pair.analyze({1.L, 0.L});
    near(a[1], -expected, "reversed band order");
    Mfcc zero(2, 2, 0);
    const auto& z = zero.analyze({0, 4});
    near(z[0], std::log(4.L) / std::sqrt(2.L), "zero dB floor");
    near(z[1], -z[0], "positive power above zero dB");

    Mfcc bank(31, 18, -60.);
    Powers powers(31, .3L);
    powers[3] = .8L;
    const auto* original = bank.analyze(powers).data();
    for (long double level : {0.L, 1e-14L, 1e-6L, .3L, 1.L, 2.L}) {
        std::fill(powers.begin(), powers.end(), level);
        const auto& result = bank.analyze(powers);
        check(result.size() == 18 && result.data() == original, "reused output buffer");
        near(result[0], std::sqrt(31.L) * std::log(std::max(1e-6L, level)), "constant c0");
        for (unsigned k = 1; k < result.size(); ++k) check(result[k] == 0, "constant higher coefficient");
    }
}

long double round_trip(unsigned bands, double floor_db) {
    Mfcc full(bands, bands, floor_db);
    const unsigned count = std::max(1u, bands / 3);
    Mfcc prefix(bands, count, floor_db);
    std::mt19937 rng(1921 + bands);
    Powers powers(bands), expected(bands);
    const auto floor_log = std::log(10.L) * floor_db / 10;
    for (unsigned j = 0; j < bands; ++j) {
        const auto log_value = 4.L - static_cast<long double>(rng() % 7001) / 100;
        powers[j] = j % 9 ? std::exp(log_value) : 0.L;
        expected[j] = j % 9 ? std::max(log_value, floor_log) : floor_log;
    }
    const auto& c = full.analyze(powers);
    const auto& short_c = prefix.analyze(powers);
    check(short_c.size() == count && std::equal(short_c.begin(), short_c.end(), c.begin()),
          "coefficient prefix differs from full transform");

    // Independent DCT-III synthesis using a cosine recurrence for each
    // output position. Parseval compares energies in the two domains.
    long double worst = 0, input_energy = 0, output_energy = 0;
    for (unsigned j = 0; j < bands; ++j) {
        const auto cosine = std::cos(pi * (2 * j + 1) / (2 * bands));
        long double previous = 1, current = cosine, sum = 0;
        for (unsigned k = 1; k < bands; ++k) {
            sum += c[k] * current;
            const auto next = 2 * cosine * current - previous;
            previous = current;
            current = next;
        }
        const auto reconstructed = (c[0] + std::sqrt(2.L) * sum) / std::sqrt(static_cast<long double>(bands));
        worst = std::max(worst, std::abs(reconstructed - expected[j]));
        input_energy += expected[j] * expected[j];
        output_energy += static_cast<long double>(c[j]) * c[j];
    }
    check(worst < 2e-9L, "DCT-III synthesis error");
    near(output_energy, input_energy, "orthonormal energy");
    return worst;
}

void invalid() {
    reject([] { Mfcc bad(0, 0, -20); });
    reject([] { Mfcc bad(257, 1, -20); });
    reject([] { Mfcc bad(8, 0, -20); });
    reject([] { Mfcc bad(8, 9, -20); });
    const auto nan = std::numeric_limits<double>::quiet_NaN();
    const auto inf = std::numeric_limits<double>::infinity();
    for (double floor : {nan, inf, -inf, .1, std::nextafter(-240., -241.)}) {
        reject([&] { Mfcc bad(4, 2, floor); });
    }
    Mfcc bank(4, 3, -40);
    const auto& result = bank.analyze({1.L, .5L, .25L, 0.L});
    const auto before = result;
    reject([&] { bank.analyze(Powers(3)); });
    reject([&] { bank.analyze(Powers(5)); });
    for (double p : {nan, inf, -inf, -.1}) {
        reject([&] { bank.analyze({2.L, .1L, 0.L, p}); });
    }
    check(result == before, "invalid frame mutated prior coefficients");
}
}  // namespace

int main() {
    directed();
    invalid();
    long double worst = 0;
    for (unsigned n : {1u, 2u, 3u, 11u, 40u, 127u, 256u}) {
        for (auto floor : {-240., -80., -12.5, 0.}) worst = std::max(worst, round_trip(n, floor));
    }
    std::cout << "MFCC tests passed, maximum log-power reconstruction error " << worst << '\n';
}
