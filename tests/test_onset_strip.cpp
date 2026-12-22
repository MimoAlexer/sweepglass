#include "onset_strip.hpp"

#include <algorithm>
#include <cmath>
#include <iostream>
#include <limits>
#include <random>
#include <stdexcept>

namespace {

using sweepglass::Flux;
using sweepglass::OnsetMark;
using sweepglass::OnsetStrip;
using Count = std::uint64_t;
constexpr auto largest = std::numeric_limits<Count>::max();
static_assert(OnsetStrip::columns == 192);

void check(bool pass, const char* message) {
    if (!pass) throw std::runtime_error(message);
}

template<class Function>
void rejects(Function fn) {
    try {
        fn();
    } catch (const std::invalid_argument&) {
        return;
    }
    throw std::runtime_error("invalid onset mark accepted");
}

// Exact floor((192 * position + offset) / extent) by repeated addition.
// Reduce each addend before adding, so even the widest input fits in uint64_t.
unsigned column(Count position, Count extent, bool centers) {
    const Count offset = centers ? 96 : 0;
    auto quotient = offset / extent;
    auto remainder = offset % extent;
    for (unsigned i = 0; i < 192; ++i) {
        if (remainder >= extent - position) {
            remainder -= extent - position;
            ++quotient;
        } else {
            remainder += position;
        }
    }
    return static_cast<unsigned>(quotient);
}

void verify(const OnsetMark& mark, Count first_id, Count last_id, Count first, Count last,
            Count peak, Flux expected) {
    check(mark.first_id == first_id && mark.last_id == last_id, "onset ID range");
    check(mark.first == first && mark.last == last && mark.peak == peak, "positions or earliest peak");
    check(mark.flux.rise == expected.rise && mark.flux.fall == expected.fall &&
          mark.flux.rise_bin == expected.rise_bin, "strongest rise metadata");
}

void check_boundaries(Count extent, bool centers, std::mt19937_64& rng) {
    std::vector<Count> positions{0, extent - 1};
    for (unsigned k = 1; k < 192; ++k) {
        // Independently locate the first position at or beyond each boundary.
        Count lo = 0, hi = extent;
        while (lo < hi) {
            const auto mid = lo + (hi - lo) / 2;
            if (column(mid, extent, centers) < k) lo = mid + 1;
            else hi = mid;
        }
        if (lo > 0) positions.push_back(lo - 1);
        if (lo < extent) positions.push_back(lo);
        if (lo < extent - 1) positions.push_back(lo + 1);
    }
    for (unsigned i = 0; i < 256; ++i) positions.push_back(rng() % extent);
    std::sort(positions.begin(), positions.end());
    positions.erase(std::unique(positions.begin(), positions.end()), positions.end());

    OnsetStrip strip(extent, centers);
    std::vector<Flux> values;
    std::vector<unsigned> buckets;
    for (auto pos : positions) {
        const Flux flux{static_cast<double>(1 + rng() % 7) / 8,
                        static_cast<double>(rng() % 17) / 16, static_cast<unsigned>(rng() % 32769)};
        strip.add(pos, flux);
        values.push_back(flux);
        buckets.push_back(column(pos, extent, centers));
    }

    std::size_t row = 0;
    for (std::size_t first = 0; first < positions.size();) {
        std::size_t end = first + 1;
        while (end < positions.size() && buckets[end] == buckets[first]) ++end;
        const auto* best = std::max_element(values.data() + first, values.data() + end,
            [](Flux a, Flux b) { return a.rise < b.rise; });
        const auto peak = static_cast<std::size_t>(best - values.data());
        verify(strip.groups().at(row++), first + 1, end, positions[first], positions[end - 1],
               positions[peak], *best);
        first = end;
    }
    check(row == strip.groups().size() && row <= 192, "occupied column count");
}

void check_dense(bool centers) {
    constexpr Count per_column = 8192, extent = 192 * per_column;
    OnsetStrip strip(extent, centers);
    const OnsetMark* storage = nullptr;
    for (Count pos = 0; pos < extent; ++pos) {
        const auto j = static_cast<unsigned>(pos % per_column);
        const double rise = j == 113 || j == 301 ? 1.0 : 0.5;
        strip.add(pos, {rise, static_cast<double>(j) / per_column, j});
        if (!pos) storage = strip.groups().data();
        check(strip.groups().data() == storage, "storage reallocated");
    }
    check(strip.groups().size() == 192, "dense group count");
    for (unsigned i = 0; i < 192; ++i) {
        const auto start = i * per_column;
        verify(strip.groups()[i], start + 1, start + per_column, start, start + per_column - 1,
               start + 113, {1, 113.0 / per_column, 113});
    }
}

void check_semantics() {
    OnsetStrip starts(193, false), centers(193, true);
    for (auto* strip : {&starts, &centers}) {
        check(strip->groups().empty(), "empty onset strip");
        strip->add(0, {1, 0, 4});
        strip->add(1, {1, 0.75, 29});
    }
    check(starts.groups().size() == 1 && centers.groups().size() == 2, "half-step distinction");
    verify(starts.groups()[0], 1, 2, 0, 1, 0, {1, 0, 4});
    verify(centers.groups()[1], 2, 2, 1, 1, 1, {1, 0.75, 29});

    OnsetStrip strip(largest, true);
    strip.add(0, {std::numeric_limits<double>::denorm_min(), 0, 0});
    strip.add(1, {1, 0.25, 3});
    const double higher = std::nextafter(1.0, 2.0);
    strip.add(2, {higher, 0, 11});
    strip.add(3, {higher, 1, 1});
    strip.add(largest - 1, {0.5, 0, 2});
    verify(strip.groups()[0], 1, 4, 0, 3, 2, {higher, 0, 11});
    verify(strip.groups()[1], 5, 5, largest - 1, largest - 1, largest - 1, {0.5, 0, 2});
}

void check_validation() {
    rejects([] { OnsetStrip invalid(0, false); });
    OnsetStrip strip(1920, false);
    strip.add(1, {0.25, 0, 0});
    rejects([&] { strip.add(1, {1, 0, 1}); });
    rejects([&] { strip.add(0, {1, 0, 1}); });
    rejects([&] { strip.add(1920, {1, 0, 1}); });
    rejects([&] { strip.add(largest, {1, 0, 1}); });
    rejects([&] { strip.add(2, {0, 1, 1}); });
    for (double bad : {-1.0, std::numeric_limits<double>::quiet_NaN(),
                       std::numeric_limits<double>::infinity()}) {
        rejects([&] { strip.add(2, {bad, 0, 1}); });
        rejects([&] { strip.add(2, {1, bad, 1}); });
    }
    strip.add(2, {0.5, 0, 17});
    verify(strip.groups().at(0), 1, 2, 1, 2, 2, {0.5, 0, 17});
}

}  // namespace

int main() {
    try {
        check_semantics();
        check_validation();
        std::mt19937_64 rng(713);
        constexpr Count cutoff = largest / 1048576;
        constexpr Count extents[]{1, 2, 15, 191, 192, 193, 383, 384, 385, 4001, cutoff - 1,
                                  cutoff, cutoff + 1, largest / 2, largest - 191, largest - 1, largest};
        for (bool centers : {false, true}) {
            for (auto n : extents) check_boundaries(n, centers, rng);
            check_dense(centers);
        }
        std::cout << "Onset strip tests passed (34 integer reference grids)\n";
    } catch (const std::exception& error) {
        std::cerr << "Onset strip test failed: " << error.what() << '\n';
        return 1;
    }
}
