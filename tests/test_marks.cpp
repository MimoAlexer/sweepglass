#include "marks.hpp"

#include <algorithm>
#include <iostream>
#include <limits>
#include <random>
#include <stdexcept>
#include <vector>

namespace {

using sweepglass::EventStrip;
using sweepglass::Mark;
using Count = std::uint64_t;
constexpr Count largest = std::numeric_limits<Count>::max();
constexpr Count width = 1152;
static_assert(EventStrip::width == width);

void check(bool pass, const char* message) {
    if (!pass) throw std::runtime_error(message);
}

void verify(const Mark& mark, Count first, Count last, Count start, Count end) {
    check(mark.first_id == first && mark.last_id == last && mark.start == start &&
          mark.end == end, "wrong IDs or outer bounds");
}

template<class Function>
void rejects(Function fn) {
    try {
        fn();
    } catch (const std::invalid_argument&) {
        return;
    }
    throw std::runtime_error("invalid event strip input accepted");
}

void check_invalid() {
    rejects([] { EventStrip bad(0); });
    EventStrip strip(10);
    check(strip.groups().empty(), "empty strip");
    rejects([&] { strip.add(0, 0); });
    rejects([&] { strip.add(4, 3); });
    rejects([&] { strip.add(9, 11); });
    rejects([&] { strip.add(largest, 0); });
    check(strip.groups().empty(), "invalid first event changed state");
    strip.add(2, 5);
    rejects([&] { strip.add(0, 1); });
    rejects([&] { strip.add(4, 7); });
    rejects([&] { strip.add(2, 5); });
    strip.add(5, 10);
    check(strip.groups().size() == 1, "adjacent intervals split");
    verify(strip.groups()[0], 1, 2, 2, 10);

    EventStrip full(largest);
    full.add(0, largest);
    rejects([&] { full.add(largest, 0); });
    rejects([&] { full.add(largest, largest); });
    rejects([&] { full.add(0, 1); });
    verify(full.groups().at(0), 1, 1, 0, largest);
}

void check_gap(Count extent, Count gap, bool merge) {
    EventStrip strip(extent);
    strip.add(0, 1);
    strip.add(1 + gap, extent);
    const auto& marks = strip.groups();
    check(marks.size() == (merge ? 1u : 2u), "wrong subpixel cutoff");
    if (merge) {
        verify(marks[0], 1, 2, 0, extent);
    } else {
        verify(marks[0], 1, 1, 0, 1);
        verify(marks[1], 2, 2, gap + 1, extent);
    }
}

void check_edges() {
    check_gap(3, 1, false);
    check_gap(width, 0, true);
    check_gap(width, 1, false);
    check_gap(width + 1, 1, true);
    check_gap(width * 10, 9, true);
    check_gap(width * 10, 10, false);
    constexpr auto q = largest / width;
    check_gap(q * width, q - 1, true);
    check_gap(q * width, q, false);
    check_gap(q * width + 1, q, true);
    check_gap(largest, q, true);
    check_gap(largest, q + 1, false);
    check_gap(largest, largest - 2, false);
}

void check_density() {
    // Exactly width groups, all separated by gaps of exactly one unit.
    EventStrip separated(width * width);
    for (Count i = 0; i < width; ++i) {
        const auto start = i * (width + 1);
        separated.add(start, start + 1);
    }
    check(separated.groups().size() == width, "maximum group count");
    for (Count i = 0; i < width; ++i) {
        const auto start = i * (width + 1);
        verify(separated.groups()[static_cast<std::size_t>(i)], i + 1, i + 1, start, start + 1);
    }
    constexpr Count n = 1000000;
    EventStrip dense(3 * n);
    for (Count i = 0; i < n; ++i) dense.add(2 * i, 2 * i + 1);
    dense.add(3 * n - 1, 3 * n);
    check(dense.groups().size() == 2, "dense chain count");
    verify(dense.groups()[0], 1, n, 0, 2 * n - 1);
    verify(dense.groups()[1], n + 1, n + 1, 3 * n - 1, 3 * n);
}

void check_reference(Count extent, std::mt19937_64& rng) {
    EventStrip strip(extent);
    struct Interval { Count start, end; };
    std::vector<Interval> events;
    const Count unit = extent / width;
    Count cursor = 0;
    while (cursor < extent && events.size() < 4096) {
        const Count gap = rng() % (3 * unit + 2);
        if (gap >= extent - cursor) break;
        const Count start = cursor + gap;
        const Count length = 1 + rng() % (unit / 4 + 1);
        cursor = start + std::min(length, extent - start);
        events.push_back({start, cursor});
        strip.add(start, cursor);
    }
    // Reference uses checked multiplication on original interval pairs.
    const auto& groups = strip.groups();
    std::size_t count = 0;
    for (std::size_t first = 0; first < events.size();) {
        std::size_t end = first + 1;
        while (end < events.size()) {
            const auto gap = events[end].start - events[end - 1].end;
            if (gap > largest / width || gap * width >= extent) break;
            ++end;
        }
        verify(groups.at(count++), first + 1, end, events[first].start, events[end - 1].end);
        first = end;
    }
    check(count == groups.size() && count <= width, "reference group count");
}

}  // namespace

int main() {
    try {
        check_invalid();
        check_edges();
        check_density();
        std::mt19937_64 rng(1024);
        for (unsigned i = 0; i < 256; ++i) {
            check_reference(1 + rng() % 65536, rng);
            check_reference(rng() | 1, rng);
            check_reference(largest - i, rng);
        }
        std::cout << "Event strip tests passed (768 random layouts)\n";
    } catch (const std::exception& error) {
        std::cerr << "Event strip test failed: " << error.what() << '\n';
        return 1;
    }
}
