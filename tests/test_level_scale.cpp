#include "level_scale.hpp"

#include <algorithm>
#include <array>
#include <cmath>
#include <cstdlib>
#include <iostream>
#include <limits>
#include <locale>
#include <random>
#include <stdexcept>
#include <string>

namespace {
using sweepglass::LevelScale;
constexpr double inf = std::numeric_limits<double>::infinity();
constexpr double nan_db = std::numeric_limits<double>::quiet_NaN();
constexpr double tiny = std::numeric_limits<double>::denorm_min();

void check(bool ok, const char* what) {
    if (!ok) throw std::runtime_error(what);
}

template<typename Error, class Op>
void reject(Op op) {
    try { op(); } catch (const Error&) { return; }
    throw std::runtime_error("invalid level or index accepted");
}

void invalid_cases() {
    for (double x : {nan_db, -inf, inf, -241.0, 0.0, tiny, std::nextafter(-240., -inf)}) {
        reject<std::invalid_argument>([&] { LevelScale scale(x); });
    }
    for (double x : {nan_db, -inf, inf, -125.0, -126.0, tiny}) {
        reject<std::invalid_argument>([&] { LevelScale scale(-125, x); });
    }
    const LevelScale scale(-240);
    reject<std::invalid_argument>([&] { scale.normalized(nan_db); });
    for (unsigned i : {7u, std::numeric_limits<unsigned>::max()}) {
        reject<std::out_of_range>([&] { scale.tick(i); });
        reject<std::out_of_range>([&] { scale.label(i); });
    }
}

void typical() {
    const LevelScale quiet(-125, -65);
    check(!quiet.relative(), "ordinary labels must be absolute");
    for (unsigned i = 0; i <= 6; ++i) {
        const int value = -65 - 10 * static_cast<int>(i);
        check(quiet.tick(i) == value && quiet.label(i) == std::to_string(value), "quiet dB tick");
        check(quiet.normalized(value) == (6.0 - i) / 6, "quiet dB position");
    }
    check(quiet.normalized(-130) == 0 && quiet.normalized(-64) == 1, "clip quiet range");
    const LevelScale normal(-90);
    check(!normal.relative() && normal.label(0) == "0" && normal.label(6) == "-90",
          "default endpoint labels");
    const LevelScale fractional(-61.5, -60);
    check(fractional.label(1) == "-60.25" && fractional.label(4) == "-61", "decimal trimming");
    struct Comma final : std::numpunct<char> {
        char do_decimal_point() const override { return ','; }
    };
    const auto prior = std::locale::global(std::locale(std::locale::classic(), new Comma));
    check(fractional.label(1) == "-60.25", "locale-dependent labels");
    std::locale::global(prior);
}

void verify_range(double floor, double ceiling) {
    const LevelScale scale(floor, ceiling);
    check(scale.tick(0) == ceiling && scale.tick(6) == floor, "exact endpoints");
    check(scale.normalized(-inf) == 0 && scale.normalized(inf) == 1, "infinite clipping");
    check(scale.normalized(floor) == 0 && scale.normalized(ceiling) == 1, "endpoint mapping");
    const bool relative = scale.relative();
    const auto span = static_cast<long double>(ceiling) - floor;
    std::string previous;
    long double previous_label = 1;
    double prior_tick = ceiling;
    for (unsigned i = 0; i <= 6; ++i) {
        const double tick = scale.tick(i);
        check(floor <= tick && tick <= prior_tick, "non-monotonic tick");
        prior_tick = tick;
        const double t = scale.normalized(tick);
        check(t >= 0 && t <= 1, "invalid normalized value");
        const auto text = scale.label(i);
        check(text.size() <= 9 && !text.empty() && text != "-0", "tick width or sign");
        check(text != previous, "duplicate labels");
        previous = text;
        if (relative && i == 0) check(text == "0", "relative ceiling");
        // Parsing labels below binary64 range needs a wider exponent.
        if (span < 1e-300L && std::numeric_limits<long double>::min_exponent >= -1021) continue;
        char* end = nullptr;
        const long double value = std::strtold(text.c_str(), &end);
        check(*end == '\0' && value < previous_label, "labels must be numeric and decreasing");
        previous_label = value;
        const long double target = (relative ? 0.L : ceiling) - i * span / 6;
        check(std::abs(value - target) <= .05L * std::abs(target), "inaccurate printed level");
    }
}

void extremes() {
    const double adjacent = std::nextafter(-90.0, 0.0);
    check(LevelScale(-90, adjacent).relative(), "adjacent dBFS levels need offsets");
    const LevelScale denorm(-8 * tiny, -2 * tiny);
    for (unsigned i = 0; i <= 6; ++i) {
        check(denorm.tick(i) == -(i + 2.0) * tiny, "subnormal tick");
        check(denorm.normalized(denorm.tick(i)) == (6.0 - i) / 6, "subnormal mapping");
    }
    if (std::numeric_limits<double>::is_iec559) {
        const std::array<std::string, 7> labels{"0", "-8.2e-325", "-1.6e-324", "-2.5e-324",
                                                "-3.3e-324", "-4.1e-324", "-4.9e-324"};
        const LevelScale smallest(-tiny);
        for (unsigned i = 0; i <= 6; ++i) check(smallest.label(i) == labels[i], "subnormal labels");
    }
    for (double low : {-240., -125., -90., -1., -.1, -.0001, -1e-15, -1e-100,
                       -1e-280, -1e-300, -1024 * tiny, -2 * tiny, -tiny}) {
        verify_range(low, 0);
        verify_range(low, std::nextafter(low, 0.0));
        verify_range(low, std::max(low * .783, std::nextafter(low, 0.0)));
    }
}

void random_ranges() {
    std::mt19937_64 generator(731);
    std::uniform_real_distribution<double> fraction(0.0, 1.0);
    for (unsigned trial = 0; trial < 400; ++trial) {
        const int exponent = -static_cast<int>(generator() % 1074);
        const double low = -std::ldexp(1 + fraction(generator), exponent);
        const double delta = std::ldexp(fraction(generator), -static_cast<int>(trial % 53));
        const double high = std::max(low * (1 - delta), std::nextafter(low, 0.));
        verify_range(low, high);
        const LevelScale scale(low, high), original(low);
        for (unsigned j = 0; j < 64; ++j) {
            const double db = low + (high - low) * fraction(generator);
            const long double ref = (static_cast<long double>(db) - low)
                                  / (static_cast<long double>(high) - low);
            check(std::abs(scale.normalized(db) - ref) < 4e-16L, "shifted mapping mismatch");
            const double level = low * (2 * fraction(generator) - .5);
            const double legacy = std::clamp(1 - level / low, 0.0, 1.0);
            check(original.normalized(level) == legacy, "PNG default mapping changed");
        }
    }
}
}  // namespace

int main() {
    invalid_cases();
    typical();
    extremes();
    random_ranges();
    std::cout << "Level scale tests passed\n";
}
