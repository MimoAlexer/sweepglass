#include "feature_rows.hpp"
#include "mfcc_delta.hpp"

#include <algorithm>
#include <cmath>
#include <iostream>
#include <limits>
#include <stdexcept>

namespace {
using sweepglass::FeatureRows;
using Row = std::vector<double>;

void check(bool ok, const char* what) {
    if (!ok) throw std::runtime_error(what);
}

template<class Error, class Fn> void reject(Fn operation) {
    try { operation(); } catch (const Error&) { return; }
    throw std::runtime_error("invalid feature row operation accepted");
}

void direct() {
    FeatureRows rows(3, 2, 1);
    const Row d{.5, -2}, a{-4, 7};
    const auto unavailable = [&](std::uint64_t n) {
        reject<std::logic_error>([&] { rows.assemble(n, d, a); });
    };
    unavailable(0);
    rows.add({.1L, 0, 9}, {-0., 5});
    rows.add({1, 2, 3}, {4, 5});
    rows.add({7, 8, 9}, {6, 5});
    reject<std::logic_error>([&] { rows.add({1, 2, 3}, d); });
    unavailable(1);
    const auto& first = rows.assemble(0, d, a);
    check(first == Row{static_cast<double>(.1L), 0, 9, 0, 5, .5, -2, -4, 7} &&
          std::signbit(first[3]), "feature order or precision");
    const auto copy = first;
    rows.add({3, 2, 1}, {-7, -8});
    unavailable(0);
    reject<std::invalid_argument>([&] { rows.assemble(1, {1}, a); });
    reject<std::invalid_argument>([&] { rows.assemble(1, d, {1, 2, 3}); });
    check(first == copy, "unexpected output overwrite");
    check(rows.assemble(1, a, d) == Row{1, 2, 3, 4, 5, -4, 7, .5, -2}, "second row");
    check(rows.assemble(2, d, a) == Row{7, 8, 9, 6, 5, .5, -2, -4, 7}, "third row");
    check(rows.assemble(3, d, a) == Row{3, 2, 1, -7, -8, .5, -2, -4, 7}, "wrapped row");
    unavailable(4);
}

void invalid() {
    reject<std::invalid_argument>([] { FeatureRows(0, 1, 2); });
    reject<std::invalid_argument>([] { FeatureRows(257, 1, 2); });
    reject<std::invalid_argument>([] { FeatureRows(2, 0, 2); });
    reject<std::invalid_argument>([] { FeatureRows(2, 3, 2); });
    reject<std::invalid_argument>([] { FeatureRows(2, 1, 0); });
    reject<std::invalid_argument>([] { FeatureRows(2, 1, 17); });
    FeatureRows rows(2, 1, 2);
    reject<std::invalid_argument>([&] { rows.add({0}, {0}); });
    reject<std::invalid_argument>([&] { rows.add({0, 0}, {0, 0}); });
    reject<std::invalid_argument>([&] { rows.add({0, -1}, {0}); });
    const auto largest = std::numeric_limits<double>::max();
    if (std::numeric_limits<long double>::max() > largest) {
        reject<std::invalid_argument>([&] { rows.add({0, std::numeric_limits<long double>::max()}, {0}); });
    }
    const double inf = std::numeric_limits<double>::infinity();
    for (double bad : {inf, -inf, std::numeric_limits<double>::quiet_NaN()}) {
        reject<std::invalid_argument>([&] { rows.add({0, bad}, {0}); });
        reject<std::invalid_argument>([&] { rows.add({0, 1}, {bad}); });
    }
    rows.add({largest, 0}, {-1});
    reject<std::invalid_argument>([&] { rows.assemble(0, {inf}, {1}); });
    reject<std::invalid_argument>([&] { rows.assemble(0, {0}, {-inf}); });
    check(rows.assemble(0, {1}, {2}) == Row{largest, 0, -1, 1, 2}, "invalid call consumed a row");
}

// Offline slopes of a scalar sequence. Each test MFCC is an affine
// transformation of this sequence, with a distinct scale or intercept.
Row slopes(const Row& x, unsigned radius) {
    Row result(x.size());
    for (std::size_t t = 0; t < x.size(); ++t) {
        long double sum = 0, norm = 0;
        for (unsigned n = 1; n <= radius; ++n) {
            const auto hi = std::min(t + n, x.size() - 1);
            const auto lo = t < n ? 0 : t - n;
            sum += n * (static_cast<long double>(x[hi]) - x[lo]);
            norm += 2 * n * n;
        }
        result[t] = static_cast<double>(sum / norm);
    }
    return result;
}

void stream(unsigned bands, unsigned count, unsigned radius, unsigned frames) {
    Row signal(frames);
    for (unsigned t = 0; t < frames; ++t) signal[t] = (t * 37 % 53) - 23.5;
    const Row d = slopes(signal, radius), a = slopes(d, radius);
    const auto power = [](unsigned t, unsigned b) { return t + (b + 1) / 1000.L; };
    const auto scale = [](unsigned i) { return 1 + i % 5; };
    const auto coeff = [&](unsigned t, unsigned i) { return scale(i) * signal[t] - i; };
    FeatureRows rows(bands, count, radius);
    unsigned next = 0;
    const double* storage = nullptr;
    sweepglass::MfccDelta regression(count, radius, [&](std::uint64_t frame, const Row& delta,
                                                       const Row& acceleration) {
        check(frame == next && next < frames, "callback frame order");
        const auto& row = rows.assemble(frame, delta, acceleration);
        if (!next) storage = row.data();
        check(row.size() == bands + 3 * count && storage == row.data(), "row shape or reuse");
        for (unsigned b = 0; b < bands; ++b) {
            check(row[b] == static_cast<double>(power(next, b)), "wrong power frame");
        }
        for (unsigned i = 0; i < count; ++i) {
            check(row[bands + i] == coeff(next, i), "wrong coefficient frame");
            check(row[bands + count + i] == delta[i] &&
                  std::abs(delta[i] - scale(i) * d[next]) < 1e-12, "wrong delta");
            check(row[bands + 2 * count + i] == acceleration[i] &&
                  std::abs(acceleration[i] - scale(i) * a[next]) < 1e-12, "wrong acceleration");
        }
        ++next;
    });
    std::vector<long double> powers(bands);
    Row coefficients(count);
    for (unsigned t = 0; t < frames; ++t) {
        for (unsigned b = 0; b < bands; ++b) powers[b] = power(t, b);
        for (unsigned i = 0; i < count; ++i) coefficients[i] = coeff(t, i);
        rows.add(powers, coefficients);
        regression.add(coefficients);
        check(next == (t < 2 * radius ? 0 : t + 1 - 2 * radius), "callback latency");
    }
    regression.finish();
    check(next == frames, "incomplete feature stream");
}
}  // namespace

int main() {
    direct();
    invalid();
    for (unsigned r = 1; r <= 16; ++r) {
        for (unsigned n : {0u, 1u, 2u, r, 2 * r, 2 * r + 1, 9 * r + 1}) stream(7, 3, r, n);
    }
    stream(1, 1, 1, 37);
    stream(256, 256, 16, 97);
    stream(40, 13, 2, 4097);
    std::cout << "Feature row and MFCC delta integration tests passed\n";
}
