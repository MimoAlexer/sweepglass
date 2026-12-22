#include "error_ranges.hpp"

#include <array>
#include <iostream>
#include <limits>
#include <vector>

namespace {
using sweepglass::ErrorRange;
using sweepglass::ErrorRanges;
using U64 = std::uint64_t;
constexpr auto maximum = std::numeric_limits<U64>::max();
constexpr auto tiny = std::numeric_limits<double>::denorm_min();

void check(bool ok, const char* message) {
    if (!ok) throw std::runtime_error(message);
}

template<class Error, class Fn> void reject(Fn operation) {
    try { operation(); } catch (const Error&) { return; }
    throw std::runtime_error("expected range exception");
}

void same(const ErrorRange& actual, const ErrorRange& expected) {
    check(actual.first == expected.first && actual.last == expected.last
          && actual.exceeded == expected.exceeded && actual.peak_offset == expected.peak_offset
          && actual.peak == expected.peak, "wrong error range");
}

unsigned exhaustive() {
    // Independent offline oracle: fill each short interior zero run, then
    // count only original ones in the resulting connected components.
    constexpr unsigned width = 12;
    unsigned cases = 0;
    for (unsigned n = 0; n <= width; ++n) {
        for (unsigned mask = 0; mask < (1u << n); ++mask) {
            const auto hit = [mask](unsigned i) { return (mask & (1u << i)) != 0; };
            const auto rank = [mask](unsigned i) { return (i * 5 + mask) % 9; };
            const auto magnitude = [&](unsigned i) { return (1 + rank(i) / 3) * .25; };
            for (unsigned gap = 0; gap <= n + 1; ++gap) {
                std::array<bool, width> filled{};
                std::array<ErrorRange, width> actual{};
                unsigned emitted = 0;
                ErrorRanges stream(gap, [&](const auto& range) { actual.at(emitted++) = range; });
                for (unsigned i = 0; i < n; ++i) {
                    filled[i] = hit(i);
                    if (hit(i)) {
                        const double tail = (static_cast<int>(rank(i) % 3) - 1) * tiny;
                        stream.add(i, magnitude(i), tail);
                    }
                }
                stream.finish();
                stream.finish();
                for (unsigned i = 0; i < n;) {
                    if (hit(i)) { ++i; continue; }
                    const unsigned start = i;
                    while (i < n && !hit(i)) ++i;
                    if (start && i < n && i - start <= gap) {
                        for (auto j = start; j < i; ++j) filled[j] = true;
                    }
                }
                unsigned expected = 0;
                for (unsigned i = 0; i < n;) {
                    if (!filled[i]) { ++i; continue; }
                    const unsigned first = i;
                    unsigned violations = 0, peak = first;
                    while (i < n && filled[i]) {
                        if (hit(i)) {
                            ++violations;
                            if (rank(i) > rank(peak)) peak = i;
                        }
                        ++i;
                    }
                    same(actual.at(expected++), {first, i - 1, violations, peak, magnitude(peak)});
                }
                check(expected == emitted, "missing or duplicate range");
                ++cases;
            }
        }
    }
    return cases;
}

void large_offsets() {
    for (const auto gap : {maximum, maximum - 1, maximum - 2}) {
        std::vector<ErrorRange> ranges;
        ErrorRanges stream(gap, [&](const auto& r) { ranges.push_back(r); });
        stream.add(0, 1., 0.);
        stream.add(maximum, 1., tiny);
        check(ranges.size() == (gap < maximum - 1 ? 1u : 0u), "wrong emission time");
        stream.finish();
        if (gap < maximum - 1) {
            check(ranges.size() == 2, "split across huge gap");
            same(ranges[0], {0, 0, 1, 0, 1.});
            same(ranges[1], {maximum, maximum, 1, maximum, 1.});
        } else {
            check(ranges.size() == 1, "bridge huge gap");
            same(ranges[0], {0, maximum, 2, maximum, 1.});
        }
    }

    std::vector<ErrorRange> ranges;
    ErrorRanges stream(0, [&](const auto& r) { ranges.push_back(r); });
    stream.add(maximum - 6, 1., -tiny);
    stream.add(maximum - 5, 1., 0.);
    stream.add(maximum - 4, 1., tiny);
    stream.add(maximum - 3, 1., tiny);
    stream.add(maximum - 1, 1., -tiny);
    stream.add(maximum, 1., 0.);
    stream.finish();
    check(ranges.size() == 2, "near-maximum consecutive offsets");
    same(ranges[0], {maximum - 6, maximum - 3, 4, maximum - 4, 1.});
    same(ranges[1], {maximum - 1, maximum, 2, maximum, 1.});
}

void long_stream() {
    unsigned emitted = 0;
    ErrorRanges stream(2, [&](const auto& r) {
        const U64 start = 11 + 10 * emitted;
        same(r, {start, start + 6, 3, start + 3, 2.});
        ++emitted;
    });
    for (U64 i = 0; i < 10000; ++i) {
        stream.add(11 + 10 * i, .5, 0.);
        stream.add(14 + 10 * i, 2., 0.);
        stream.add(17 + 10 * i, 2., 0.);
    }
    stream.finish();
    check(emitted == 10000, "long streaming run");
}

void invalid() {
    reject<std::invalid_argument>([] { ErrorRanges missing(0, {}); });
    unsigned emitted = 0;
    ErrorRanges stream(0, [&](const auto& r) { same(r, {8, 9, 2, 8, 1.}); ++emitted; });
    stream.add(8, 1., 0.);
    reject<std::invalid_argument>([&] { stream.add(8, .5, 0.); });
    reject<std::invalid_argument>([&] { stream.add(7, .5, 0.); });
    reject<std::invalid_argument>([&] { stream.add(9, 0., 0.); });
    reject<std::invalid_argument>([&] { stream.add(9, 2.5, 0.); });
    reject<std::invalid_argument>([&] { stream.add(9, 1., std::numeric_limits<double>::infinity()); });
    stream.add(9, .5, 0.);
    stream.finish();
    stream.finish();
    reject<std::logic_error>([&] { stream.add(10, 1., 0.); });
    check(emitted == 1, "invalid operations changed range");

    struct Failure {};
    unsigned calls = 0;
    ErrorRanges fail(0, [&](const auto&) { ++calls; throw Failure{}; });
    fail.add(3, 1., 0.);
    reject<Failure>([&] { fail.add(5, 1., 0.); });
    fail.finish();
    reject<std::logic_error>([&] { fail.add(6, 1., 0.); });
    check(calls == 1, "retried failed range sink");
}
}  // namespace

int main() {
    const auto count = exhaustive();
    large_offsets();
    long_stream();
    invalid();
    std::cout << "error ranges passed " << count << " mask and gap combinations\n";
}
