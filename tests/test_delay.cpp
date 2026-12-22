#include "delay.hpp"

#include <algorithm>
#include <cmath>
#include <iostream>
#include <limits>
#include <numeric>
#include <random>
#include <stdexcept>

namespace {

using sweepglass::DelayEstimate;
using sweepglass::DelayMeter;
using Signal = std::vector<double>;

void check(bool pass, const char* message) {
    if (!pass) throw std::runtime_error(message);
}

void near(double actual, double expected, const char* message) {
    check(std::abs(actual - expected) < 2e-14, message);
}

void blank(const DelayEstimate& result, unsigned limit) {
    check(result.limit == limit && !result.lag && !result.correlation && !result.runner_up,
          "expected unmeasurable frame");
}

// Independent direct sums. Form the means without shifting the origin,
// and evaluate only the common indices for each signed lag.
DelayEstimate direct(const Signal& l, const Signal& r, unsigned valid, unsigned radius) {
    const long double lm = std::accumulate(l.begin(), l.begin() + valid, 0.0L) / valid;
    const long double rm = std::accumulate(r.begin(), r.begin() + valid, 0.0L) / valid;
    long double le = 0, re = 0;
    for (unsigned i = 0; i < valid; ++i) {
        le += (l[i] - lm) * (l[i] - lm);
        re += (r[i] - rm) * (r[i] - rm);
    }
    DelayEstimate result{};
    result.limit = std::min(valid / 2, radius);
    if (valid < 4 || le == 0 || re == 0) return result;
    const int bound = static_cast<int>(result.limit);
    const auto score = [&](int lag) {
        const int end = static_cast<int>(valid) - std::max(0, lag);
        long double sum = 0;
        for (int i = std::max(0, -lag); i < end; ++i) {
            sum += (l[static_cast<unsigned>(i)] - lm) * (r[static_cast<unsigned>(i + lag)] - rm);
        }
        return static_cast<double>(sum / std::sqrt(le * re));
    };
    // Visit zero, then negative and positive lags at each distance. Find
    // the earliest candidate within tolerance of the strongest magnitude.
    std::vector<int> lags{0};
    for (int d = 1; d <= bound; ++d) {
        lags.push_back(-d);
        lags.push_back(d);
    }
    std::vector<double> values;
    for (int lag : lags) values.push_back(score(lag));
    double largest = 0;
    for (double x : values) largest = std::max(largest, std::abs(x));
    std::size_t chosen = 0;
    while (std::abs(values.at(chosen)) < largest - 1e-12) ++chosen;
    result.lag = lags[chosen];
    result.correlation = values[chosen];
    values[chosen] = 0;
    double runner = 0;
    for (double x : values) runner = std::max(runner, std::abs(x));
    result.runner_up = runner;
    return result;
}

void check_reference() {
    constexpr unsigned n = 256;
    std::mt19937 rng(935);
    std::uniform_int_distribution<int> code(-1024, 1023);
    double worst = 0;
    for (unsigned radius : {1u, 13u, n / 2}) {
        DelayMeter meter(n, radius);
        for (unsigned valid = n; valid >= 4; --valid) {
            Signal l(n, std::numeric_limits<double>::quiet_NaN()), r(valid);
            for (unsigned i = 0; i < valid; ++i) {
                l[i] = code(rng) / 2048.0 + 0.25;
                r[i] = code(rng) / 2048.0 - 0.375;
            }
            const auto a = direct(l, r, valid, radius);
            const auto b = meter.measure(l, r, valid);
            check(a.limit == b.limit && a.lag == b.lag, "direct lag or search bound");
            const double delta = std::abs(a.correlation.value() - b.correlation.value());
            const double other = std::abs(a.runner_up.value() - b.runner_up.value());
            worst = std::max({worst, delta, other});
            check(delta < 2e-14 && other < 2e-14, "direct signed score or runner-up");
        }
    }
    std::cout << "Delay: 759 direct frames, max score error " << worst << '\n';
}

void check_shifts() {
    Signal l(64, 0.375), r(64, -0.625);
    l[8] += 0.5;
    l[9] -= 0.5;
    r[40] -= 0.25;
    r[41] += 0.25;
    DelayMeter meter(64, 32);
    const auto lag = meter.measure(l, r, 64);
    check(lag.lag == 32 && lag.limit == 32, "positive right delay at upper bound");
    near(lag.correlation.value(), -1, "inverted and attenuated delay");
    near(lag.runner_up.value(), 0.5, "adjacent runner-up");
    const auto lead = meter.measure(r, l, 64);
    check(lead.lag == -32, "negative right lead");
    near(lead.correlation.value(), -1, "channel swap");
    const auto limited = DelayMeter(64, 31).measure(l, r, 64);
    check(limited.lag == 31, "best lag inside a limited search");
    near(limited.correlation.value(), 0.5, "fixed full-frame normalization");

    // Opposite ends would align perfectly at -2 under circular correlation.
    Signal a(16), b(16);
    a[0] = b[14] = 1;
    a[1] = b[15] = -1;
    const auto no_wrap = meter.measure(a, b, 16);
    check(no_wrap.limit == 8 && no_wrap.lag == 0, "linear support");
    near(no_wrap.correlation.value(), 0, "circular peak");
    near(no_wrap.runner_up.value(), 0, "circular runner-up");
}

void check_ties() {
    DelayMeter meter(32, 12);
    Signal x(32), y(32);
    const auto pair = [](Signal& s, unsigned pos, double gain) {
        s[pos] = 0.5 * gain;
        s[pos + 1] = -0.5 * gain;
    };
    pair(x, 12, 1);
    pair(y, 9, -1);
    pair(y, 15, 1);
    const auto tie = meter.measure(x, y, 32);
    check(tie.lag == -3, "negative lag breaks equal-distance tie");
    near(tie.correlation.value(), -std::sqrt(0.5), "retain signed score");
    near(tie.runner_up.value(), std::sqrt(0.5), "tied runner-up");

    // Adjacent peak magnitudes differ by about 0.69e-12, while the
    // extremes differ by 1.39e-12. Zero is outside the global tolerance.
    y.assign(32, 0);
    pair(y, 6, 1 + 2.4e-12);
    pair(y, 9, 1 + 1.2e-12);
    pair(y, 12, 1);
    const auto close = meter.measure(x, y, 32);
    check(close.lag == -3, "chained near-ties");
    check(close.runner_up.value() > close.correlation.value(), "stronger runner-up retained");
    near(close.runner_up.value(), direct(x, y, 32, 12).runner_up.value(), "near-tie runner-up");
    pair(y, 6, 1);
    pair(y, 9, 1);
    check(meter.measure(x, y, 32).lag == 0, "prefer zero on exact tie");
}

void check_precision() {
    constexpr unsigned n = 65536;
    constexpr double lsb = 1.0 / 2147483648.0;
    Signal l(n, 1 - 3 * lsb), r(n, 1 - 3 * lsb);
    DelayMeter meter(n, n / 2);
    l[0] += lsb;
    blank(meter.measure(l, r, n), n / 2);
    r[0] -= lsb;
    const auto result = meter.measure(l, r, n);
    check(result.lag == 0, "single PCM32 count above near-full DC");
    near(result.correlation.value(), -1, "one-count inversion");
    near(result.runner_up.value(), 0.5 / (n - 1), "single-count runner-up");
    check(result.correlation.value() >= -1 && result.runner_up.value() <= 1, "bounded scores");
}

void check_packed_edges() {
    // An alternating signal places energy in the self-paired Nyquist slot.
    // Adjacent lags have the opposite sign and one fewer overlapping sample.
    for (unsigned n = 16; n <= 65536; n *= 2) {
        DelayMeter meter(n, n / 2);
        Signal l(n), r(n);
        for (unsigned i = 0; i < n; ++i) {
            const double sign = i % 2 ? -1.0 : 1.0;
            l[i] = 0.375 + sign * 0.25;
            r[i] = -0.25 - sign * 0.125;
        }
        const auto peak = meter.measure(l, r, n);
        check(peak.lag == 0, "packed Nyquist lag");
        near(peak.correlation.value(), -1, "packed Nyquist sign and gain");
        near(peak.runner_up.value(), 1.0 - 1.0 / n, "packed Nyquist neighboring lag");
    }
}

void check_tie_cutoff() {
    // Two separated zero-mean doublets give opposite signs and analytically
    // known scores. Their gap is (gain - 1) / hypot(1, gain), a few ulps
    // on either side of the 1e-12 decision threshold in these cases.
    for (unsigned n : {32u, 2048u, 65536u}) {
        DelayMeter meter(n, 8);
        Signal l(n), r(n);
        const auto p = n / 4;
        l[p] = r[p + 1] = 0.5;
        l[p + 1] = r[p] = -0.5;
        for (const double gain : {1.0 + 1.41e-12, 1.0 + 1.42e-12, 1.0}) {
            r[p + 5] = 0.5 * gain;
            r[p + 6] = -0.5 * gain;
            const auto fit = meter.measure(l, r, n);
            const double norm = std::hypot(1.0, gain);
            const bool tie = (gain - 1.0) / norm <= 1e-12;
            check(fit.lag == (tie ? 0 : 5), "decision near the tie cutoff");
            near(fit.correlation.value(), (tie ? -1.0 : gain) / norm, "cutoff polarity");
            near(fit.runner_up.value(), (tie ? gain : 1.0) / norm, "cutoff runner-up");
        }
    }
}

template<class Function>
void rejects(Function fn) {
    try {
        fn();
    } catch (const std::invalid_argument&) {
        return;
    }
    throw std::runtime_error("invalid delay input accepted");
}

void check_limits() {
    for (unsigned n : {0u, 8u, 17u, 131072u}) rejects([&] { DelayMeter invalid(n, 1); });
    rejects([] { DelayMeter invalid(16, 0); });
    rejects([] { DelayMeter invalid(16, 9); });
    DelayMeter meter(16, 8);
    Signal x(16, 0.3), y(16);
    y[0] = 1;
    blank(meter.measure(x, y, 16), 8);
    blank(meter.measure(y, x, 15), 7);
    x[1] = -0.8;
    for (unsigned n : {1u, 2u, 3u}) blank(meter.measure(x, y, n), n / 2);
    rejects([&] { meter.measure(x, y, 0); });
    rejects([&] { meter.measure(Signal(17), Signal(17), 17); });
    rejects([&] { meter.measure(Signal(15), y, 16); });
    rejects([&] { meter.measure(x, Signal(15), 16); });
    x.back() = std::numeric_limits<double>::infinity();
    rejects([&] { meter.measure(x, y, 16); });
    y[3] = std::numeric_limits<double>::quiet_NaN();
    rejects([&] { meter.measure(x, y, 4); });
    blank(meter.measure(x, y, 3), 1);
}

}  // namespace

int main() {
    try {
        check_reference();
        check_shifts();
        check_ties();
        check_precision();
        check_packed_edges();
        check_tie_cutoff();
        check_limits();
        std::cout << "Delay tests passed\n";
    } catch (const std::exception& error) {
        std::cerr << "Delay test failed: " << error.what() << '\n';
        return 1;
    }
}
