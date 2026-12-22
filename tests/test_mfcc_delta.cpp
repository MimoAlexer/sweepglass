#include "mfcc_delta.hpp"

#include <algorithm>
#include <cmath>
#include <iostream>
#include <limits>
#include <stdexcept>

namespace {
using sweepglass::MfccDelta;
using Row = std::vector<double>;
using Matrix = std::vector<Row>;

void check(bool ok, const char* what) {
    if (!ok) throw std::runtime_error(what);
}

template<class Error, class Fn> void reject(Fn operation) {
    try { operation(); } catch (const Error&) { return; }
    throw std::runtime_error("invalid MFCC delta operation accepted");
}

// Offline oracle: materialize both endpoint extensions and fit a straight
// line over the whole signed offset range. Repeat on the finite delta matrix.
Matrix slopes(const Matrix& values, unsigned radius) {
    if (values.empty()) return {};
    Matrix padded(radius, values.front());
    padded.insert(padded.end(), values.begin(), values.end());
    padded.resize(values.size() + 2 * radius, values.back());
    Matrix output(values.size(), Row(values.front().size()));
    for (std::size_t t = 0; t < values.size(); ++t) {
        for (std::size_t c = 0; c < values[t].size(); ++c) {
            long double xy = 0, xx = 0;
            for (unsigned i = 0; i <= 2 * radius; ++i) {
                const long double offset = static_cast<int>(i) - static_cast<int>(radius);
                xy += offset * (static_cast<long double>(padded[t + i][c]) - values[t][c]);
                xx += offset * offset;
            }
            output[t][c] = static_cast<double>(xy / xx);
        }
    }
    return output;
}

void same(const Row& actual, const Row& expected) {
    check(actual.size() == expected.size(), "coefficient width");
    for (std::size_t c = 0; c < actual.size(); ++c) {
        check(std::abs(actual[c] - expected[c]) < 3e-14 * std::max(1., std::abs(expected[c])),
              "direct regression mismatch");
    }
}

void compare(unsigned count, unsigned radius, unsigned frames) {
    Matrix x(frames, Row(count));
    for (unsigned t = 0; t < frames; ++t) {
        for (unsigned c = 0; c < count; ++c) {
            x[t][c] = c == 0 ? -45.75 : std::cos(.041 * (1 + c) * (t + 1)) + ((t + 3 * c) % 7);
        }
    }
    const auto delta = slopes(x, radius);
    const auto acceleration = slopes(delta, radius);
    std::size_t next = 0;
    const double* d_buffer = nullptr;
    const double* a_buffer = nullptr;
    MfccDelta stream(count, radius, [&](std::uint64_t t, const Row& d, const Row& a) {
        check(t == next && next < frames, "missing, duplicated or unordered frame");
        same(d, delta[next]);
        same(a, acceleration[next]);
        check(d[0] == 0 && a[0] == 0, "constant channel changed");
        if (!next) { d_buffer = d.data(); a_buffer = a.data(); }
        check(d.data() == d_buffer && a.data() == a_buffer, "callback storage changed");
        ++next;
    });
    for (unsigned t = 0; t < frames; ++t) {
        stream.add(x[t]);
        std::fill(x[t].begin(), x[t].end(), -999.);  // Caller may reuse its row immediately.
        check(next == (t + 1 > 2 * radius ? t + 1 - 2 * radius : 0), "streaming latency");
    }
    stream.finish();
    check(next == frames, "incomplete flush");
}

void examples() {
    // A two-frame difference is constant across the finite delta sequence,
    // so its replicated acceleration is exactly zero, even for a wide radius.
    for (unsigned r : {1u, 2u, 16u}) {
        unsigned emitted = 0;
        MfccDelta two(1, r, [&](std::uint64_t t, const Row& d, const Row& a) {
            check(t == emitted++ && d[0] == 9. / (2 * r + 1) && a[0] == 0, "two-frame endpoints");
        });
        two.add({-3});
        two.add({3});
        two.finish();
        check(emitted == 2, "missing two-frame output");
    }
    const Row d{.5, 1, 1, 1, .5};
    const Row a{.25, .25, 0, -.25, -.25};
    MfccDelta ramp(1, 1, [&](std::uint64_t t, const Row& first, const Row& second) {
        check(first[0] == d.at(t) && second[0] == a.at(t), "ramp derivative at boundary");
    });
    for (double i = 0; i < 5; ++i) ramp.add({i});
    ramp.finish();

    MfccDelta polynomial(2, 4, [](std::uint64_t t, const Row& first, const Row& second) {
        if (t < 8 || t >= 121) return;
        check(first[0] == 3 && first[1] == 2 * static_cast<double>(t)
              && second[0] == 0 && second[1] == 2, "polynomial interior");
    });
    for (double t = 0; t < 129; ++t) polynomial.add({3 * t + 7, t * t});
    polynomial.finish();
}

void invalid() {
    const MfccDelta::Sink noop = [](auto, const Row&, const Row&) {};
    reject<std::invalid_argument>([&] { MfccDelta bad(0, 1, noop); });
    reject<std::invalid_argument>([&] { MfccDelta bad(257, 1, noop); });
    reject<std::invalid_argument>([&] { MfccDelta bad(2, 0, noop); });
    reject<std::invalid_argument>([&] { MfccDelta bad(2, 17, noop); });
    reject<std::invalid_argument>([] { MfccDelta bad(1, 1, {}); });
    unsigned count = 0;
    MfccDelta s(2, 1, [&](auto t, const Row& d, const Row& a) {
        check(t == count++ && d[0] == 1 && d[1] == -1 && a[0] == 0 && a[1] == 0, "invalid frame retained");
    });
    s.add({1, 2});
    reject<std::invalid_argument>([&] { s.add({1}); });
    reject<std::invalid_argument>([&] { s.add({1, 2, 3}); });
    reject<std::invalid_argument>([&] { s.add({0, std::numeric_limits<double>::infinity()}); });
    reject<std::invalid_argument>([&] { s.add({std::numeric_limits<double>::quiet_NaN(), 2}); });
    s.add({3, 0});
    s.finish();
    check(count == 2, "wrong frame count after invalid input");
    reject<std::logic_error>([&] { s.finish(); });
    reject<std::logic_error>([&] { s.add({1, 2}); });

    struct Failed {};
    MfccDelta broken(1, 1, [](auto, const Row&, const Row&) { throw Failed{}; });
    broken.add({0});
    reject<Failed>([&] { broken.finish(); });
    reject<std::logic_error>([&] { broken.finish(); });
}
}  // namespace

int main() {
    examples();
    invalid();
    for (unsigned r = 1; r <= 16; ++r) {
        for (unsigned n : {0u, 1u, 2u, r, 2 * r - 1, 2 * r, 2 * r + 1, 8 * r + 7}) {
            compare(5, r, n);
        }
    }
    compare(256, 16, 113);
    compare(13, 2, 4097);
    std::cout << "MFCC delta and acceleration tests passed\n";
}
