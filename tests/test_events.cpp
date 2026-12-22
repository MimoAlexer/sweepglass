#include "events.hpp"

#include <algorithm>
#include <array>
#include <charconv>
#include <cmath>
#include <cstdlib>
#include <iostream>
#include <limits>
#include <random>
#include <stdexcept>
#include <vector>

namespace {

using sweepglass::Event;
using sweepglass::EventDetector;

void check(bool pass, const char* message) {
    if (!pass) throw std::runtime_error(message);
}

void check_boundaries() {
    EventDetector detector(-10, 2, 3);
    const std::array<double, 8> power{0.01, 0.25, 0.5, 0.01, 0, 0.5, 0, 0};
    for (unsigned i = 0; i < power.size(); ++i) {
        check(!detector.update(power[i], i + 10), "closed too early");
    }
    const auto e = detector.update(0, 0);
    check(e && e->first_frame == 1 && e->last_frame == 5, "quiet edge included");
    check(e->active_frames == 3 && e->mean_band_power == 1.25 / 3.0, "bridged gap included");
    check(e->peak_frame == 2 && e->peak_bin == 12, "first maximum lost");
    detector.update(1, 4);
    detector.update(0, 0);
    detector.update(1, 5);
    check(!detector.finish(), "minimum must count active frames only");

    EventDetector exact(0, 0, 1);
    check(!exact.update(1, 0), "active frame closed");
    const auto dc = exact.update(std::nextafter(1.0, 0.0), 5);
    check(dc && dc->first_frame == 0 && dc->last_frame == 0 && dc->peak_bin == 0,
          "zero-gap boundary");
    check(!exact.finish(), "duplicate event after close");

    EventDetector eof(-240, 65535, 2);
    eof.update(1e-24, 17);
    for (unsigned i = 0; i < 65535; ++i) {
        check(!eof.update(0, 0), "maximum allowed bridge");
    }
    eof.update(1e-24, 18);
    eof.update(0, 0);
    const auto joined = eof.finish();
    check(joined && joined->active_frames == 2 && joined->last_frame == 65536 &&
          joined->first_frame == 0 && joined->peak_frame == 0, "gap or EOF flush");
    check(!eof.finish(), "duplicate EOF flush");
}

void check_thresholds() {
    // Mirror the CLI's shortest round-trip representation, including a
    // non-integer threshold whose inverse power conversion can round upward.
    for (double p : {1e-24, 1.374e-10, 0.0012473, 0.02345, 0.4, 1.0}) {
        EventDetector measure(-240, 0, 1);
        measure.update(p, 19);
        const double db = measure.finish().value().peak_band_dbfs;
        check(db == 10.0 * std::log10(p), "peak dB formula");
        std::array<char, 64> text{};
        const auto end = std::to_chars(text.data(), text.data() + text.size(), db);
        check(end.ec == std::errc{} && end.ptr < text.data() + text.size(), "format threshold");
        char* parsed = nullptr;
        const double threshold = std::strtod(text.data(), &parsed);
        check(parsed == end.ptr && threshold == db, "threshold round trip");
        EventDetector replay(threshold, 0, 1);
        replay.update(p, 19);
        check(replay.finish().has_value(), "reported dB excluded equal power");
        if (db < 0) {
            EventDetector above(std::nextafter(db, 0.0), 0, 1);
            above.update(p, 19);
            check(!above.finish(), "higher threshold accepted equal sample");
        }
    }

    EventDetector nearby(-100, 0, 1);
    nearby.update(1e-8, 10);
    nearby.update(std::nextafter(1e-8, 1.0), 11);
    check(nearby.finish().value().peak_bin == 11, "distinct powers tied in dB");

    EventDetector long_event(-240, 0, 1);
    long_event.update(1.0, 2);
    for (unsigned i = 0; i < 65536; ++i) long_event.update(1e-17, 3);
    const double mean = (1.0 + 65536 * 1e-17) / 65537;
    check(std::abs(long_event.finish().value().mean_band_power / mean - 1) < 1e-15,
          "small active powers lost");
}

struct Frame {
    double power;
    unsigned bin;
};

// Batch oracle. Extract active indices first, split their sorted list on
// oversized distances, and independently reduce each resulting group.
std::vector<Event> reference(const std::vector<Frame>& frames, double threshold,
                             unsigned gap, unsigned minimum) {
    std::vector<std::size_t> active;
    for (std::size_t i = 0; i < frames.size(); ++i) {
        if (frames[i].power > 0 && 10 * std::log10(frames[i].power) >= threshold) {
            active.push_back(i);
        }
    }
    std::vector<Event> events;
    for (auto begin = active.begin(); begin != active.end();) {
        auto end = begin + 1;
        while (end != active.end() && *end - *(end - 1) <= gap + 1) ++end;
        const auto count = static_cast<std::uint64_t>(end - begin);
        if (count >= minimum) {
            const auto peak = *std::max_element(begin, end, [&](std::size_t i, std::size_t j) {
                return frames[i].power < frames[j].power;
            });
            long double sum = 0;
            for (auto it = begin; it != end; ++it) sum += frames[*it].power;
            events.push_back({*begin, *(end - 1), count, peak, static_cast<double>(sum / count),
                              10 * std::log10(frames[peak].power), frames[peak].bin});
        }
        begin = end;
    }
    return events;
}

void check_random() {
    std::mt19937 rng(76457);
    const std::array<double, 12> levels{0, 0, 0, 1e-26, 1e-24, 1e-9, 0.0001, 0.01,
                                         0.01, 0.125, 0.75, 1.0};
    std::size_t tested = 0;
    for (unsigned trial = 0; trial < 500; ++trial) {
        const double threshold = -static_cast<double>(rng() % 241);
        const auto gap = static_cast<unsigned>(rng() % 6);
        const auto minimum = static_cast<unsigned>(1 + rng() % 7);
        std::vector<Frame> frames(rng() % 513);
        for (auto& f : frames) {
            f = {levels[rng() % levels.size()], static_cast<unsigned>(rng() % 32769)};
        }
        const auto expected = reference(frames, threshold, gap, minimum);
        EventDetector detector(threshold, gap, minimum);
        std::vector<Event> actual;
        for (auto f : frames) {
            if (auto e = detector.update(f.power, f.bin)) actual.push_back(*e);
        }
        if (auto e = detector.finish()) actual.push_back(*e);
        check(actual.size() == expected.size(), "batch count mismatch");
        for (std::size_t i = 0; i < expected.size(); ++i) {
            const auto& a = actual[i];
            const auto& b = expected[i];
            check(a.first_frame == b.first_frame && a.last_frame == b.last_frame &&
                  a.active_frames == b.active_frames && a.peak_frame == b.peak_frame &&
                  a.peak_bin == b.peak_bin && a.peak_band_dbfs == b.peak_band_dbfs,
                  "batch event mismatch");
            check(std::abs(a.mean_band_power / b.mean_band_power - 1) < 1e-13,
                  "batch mean mismatch");
        }
        tested += expected.size();
    }
    std::cout << "Batch oracle: 500 streams, " << tested << " events\n";
}

template<class F>
void rejects(F fn) {
    try {
        fn();
    } catch (const std::invalid_argument&) {
        return;
    }
    throw std::runtime_error("invalid argument accepted");
}

void check_validation() {
    const double nan = std::numeric_limits<double>::quiet_NaN();
    const double inf = std::numeric_limits<double>::infinity();
    for (double threshold : {-241.0, 0.1, nan, inf}) {
        rejects([&] { EventDetector bad(threshold, 0, 1); });
    }
    rejects([] { EventDetector bad(-20, 65536, 1); });
    rejects([] { EventDetector bad(-20, 0, 0); });
    EventDetector huge(-20, 0, std::numeric_limits<std::uint32_t>::max());
    huge.update(1, 0);
    check(!huge.finish(), "maximum minimum");
    EventDetector detector(-20, 0, 1);
    for (double power : {-0.1, nan, inf}) rejects([&] { detector.update(power, 0); });
    detector.update(0.5, 0);
    check(detector.finish().value().first_frame == 0, "bad input consumed a frame");
}

}  // namespace

int main() {
    try {
        check_boundaries();
        check_thresholds();
        check_random();
        check_validation();
        std::cout << "Event tests passed\n";
    } catch (const std::exception& error) {
        std::cerr << "Event test failed: " << error.what() << '\n';
        return 1;
    }
}
