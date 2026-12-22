#include "detected_cues.hpp"

#include <iostream>
#include <limits>
#include <stdexcept>
#include <string>

namespace {
using sweepglass::DetectedCues;
using U64 = std::uint64_t;
constexpr U64 max32 = std::numeric_limits<std::uint32_t>::max();
constexpr U64 max64 = std::numeric_limits<U64>::max();

void check(bool ok, const char* what) {
    if (!ok) throw std::runtime_error(what);
}

template<class Error = std::runtime_error, class Fn> void reject(Fn fn) {
    try { fn(); } catch (const Error& error) {
        check(std::string(error.what()).find("cue") != std::string::npos, "missing cue diagnostic");
        return;
    }
    throw std::runtime_error("invalid cue accepted");
}

void hit(const DetectedCues& list, std::size_t index, U64 id, U64 relative) {
    const auto& point = list.points().at(index);
    check(point.id == id && point.position == relative && point.sample == relative,
          "wrong cue ID or offset");
}

void endpoints() {
    reject<std::invalid_argument>([] { DetectedCues c(0, 0); });
    reject<std::invalid_argument>([] { DetectedCues c(max64, 0); });
    reject<std::invalid_argument>([] { DetectedCues c(max64, 1); });
    reject<std::invalid_argument>([] { DetectedCues c(1, max64); });
    reject<std::invalid_argument>([] { DetectedCues c(max64 - 99, 100); });

    const U64 start = max64 - 12;
    DetectedCues list(start, 12);
    list.add(0, start - 1);
    list.add(max64, 0);
    check(list.points().empty(), "out-of-range cues captured");
    list.add(7, start);
    list.add(21, start);
    list.add(0, start - 1);
    list.add(22, start + 3);
    list.add(max32 - 2, max64);
    list.add(max32, max64);
    check(list.points().size() == 5, "closed endpoints or tied markers lost");
    hit(list, 0, 7, 0);
    hit(list, 1, 21, 0);
    hit(list, 2, 22, 3);
    hit(list, 3, max32 - 2, 12);
    hit(list, 4, max32, 12);
}

void ordering() {
    DetectedCues list(10, 20);
    reject([&] { list.add(0, 10); });
    reject([&] { list.add(max32 + 1, 10); });
    reject([&] { list.add(max64, 10); });
    list.add(9, 11);
    list.add(0, 31);
    list.add(max64, max64);
    list.add(50, 9);
    reject([&] { list.add(9, 11); });
    reject([&] { list.add(9, 12); });
    reject([&] { list.add(8, 13); });
    reject([&] { list.add(10, 10); });
    list.add(10, 11);
    list.add(50, 30);
    check(list.points().size() == 3, "failed call changed the list");
    hit(list, 0, 9, 1);
    hit(list, 1, 10, 1);
    hit(list, 2, 50, 20);
}

void offsets() {
    DetectedCues wide(0, max64);
    wide.add(1, 0);
    reject([&] { wide.add(2, max32 + 1); });
    reject([&] { wide.add(2, max64); });
    wide.add(2, max32);
    hit(wide, 1, 2, max32);

    const U64 base = max64 - max32 - 1;
    DetectedCues shifted(base, max32);
    shifted.add(max64, max64);  // Outside before ID and offset checks.
    shifted.add(1, base);
    shifted.add(max32, max64 - 1);
    hit(shifted, 0, 1, 0);
    hit(shifted, 1, max32, max32);

    DetectedCues longer(base, max32 + 1);
    reject([&] { longer.add(1, max64); });  // In range but too far from start.
    longer.add(1, max64 - 1);
    hit(longer, 0, 1, max32);
}

void capacity() {
    DetectedCues list(100, 1);
    for (U64 i = 0; i < 65536; ++i) list.add(1 + 3 * i, 100 + i / 32768);
    check(list.points().size() == 65536, "wrong cue limit");
    list.add(0, 99);
    list.add(max64, max64);
    list.add(max32, 102);
    reject([&] { list.add(max32, 101); });
    check(list.points().size() == 65536, "lost markers at limit");
    for (std::size_t i = 0; i < 65536; ++i) hit(list, i, 1 + 3 * i, i / 32768);
}
}  // namespace

int main() {
    endpoints();
    ordering();
    offsets();
    capacity();
    std::cout << "Detected cue tests passed\n";
}
