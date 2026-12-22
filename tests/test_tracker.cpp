#include "tracker.hpp"

#include <algorithm>
#include <array>
#include <cmath>
#include <iostream>
#include <limits>
#include <stdexcept>
#include <vector>

namespace {

using sweepglass::Association;
using sweepglass::Detection;
using sweepglass::Tracker;

void check(bool pass, const char* message) {
    if (!pass) throw std::runtime_error(message);
}

void check_crossing(double speed, double phase, bool rounded, int missed) {
    Tracker tracker(rounded ? std::ceil(speed) : speed, 4);
    std::array<int, 3> last{};
    std::array<std::uint64_t, 3> count{};
    for (int i = -14; i <= 14; ++i) {
        double up = 100.0 + speed * (i - phase);
        double down = 100.0 - speed * (i - phase);
        if (rounded) {
            up = std::round(up);
            down = std::round(down);
        }
        const bool reverse = i % 2 != 0;
        std::vector<Detection> frame{{up, reverse ? 0.1 : 0.9}};
        // Merge coincident bins and occasionally miss one line near the crossing.
        if (up != down && i != missed) frame.push_back({down, reverse ? 0.9 : 0.1});
        if (reverse) std::reverse(frame.begin(), frame.end());
        auto links = tracker.update(frame);
        if (reverse) std::reverse(links.begin(), links.end());
        check(links.size() == frame.size(), "output count");
        if (up != down) {
            check(links[0].id == 1, "rising tone lost");
            if (links.size() == 2) check(links[1].id == 2, "falling tone lost");
        }
        for (auto link : links) {
            check(link.id == 1 || link.id == 2, "unnecessary birth");
            const auto id = static_cast<std::size_t>(link.id);
            const unsigned gap = count[id] ? static_cast<unsigned>(i - last[id] - 1) : 0;
            check(link.point == ++count[id] && link.gap == gap, "hit count or gap");
            last[id] = i;
        }
    }
}

void check_assignment() {
    // Matching 10.25 to its nearest track would force a birth at 8.5.
    Tracker constrained(2.0, 0);
    constrained.update({{10, 1}, {12, 1}});
    const auto pair = constrained.update({{10.25, 1}, {8.5, 1}});
    check(pair[0].id == 2 && pair[1].id == 1, "global gated assignment");

    // All pairings are legal. A greedy first match at 4 would leave 6
    // unnecessarily far from its assigned track. Try both input orders.
    for (const bool reverse : {false, true}) {
        Tracker free(6.0, 0);
        free.update({{0, 0.5}, {5, 0.5}});
        std::vector<Detection> frame{{4, 0.5}, {6, 0.5}};
        if (reverse) std::reverse(frame.begin(), frame.end());
        auto assignment = free.update(frame);
        if (reverse) std::reverse(assignment.begin(), assignment.end());
        check(assignment[0].id == 1 && assignment[1].id == 2, "minimum total cost");
    }

    Tracker ties(1, 0);
    for (int i = 0; i < 8; ++i) {
        const auto same = ties.update({{20, 0.5}, {20, 0.5}});
        check(same[0].id == 1 && same[1].id == 2, "unstable tie");
    }
    Tracker levels(1, 0);
    levels.update({{10, 0.125}, {10, 0.5}});
    const auto match = levels.update({{10, 0.5}, {10, 0.125}});
    check(match[0].id == 2 && match[1].id == 1, "level tie-breaker");
}

void check_lifetime() {
    Tracker tracker(1, 2);
    tracker.update({{5, 0.5}});
    tracker.update({{6, 0.5}});
    check(tracker.update({}).empty(), "empty frame");
    tracker.update({});
    const auto link = tracker.update({{9, 0.01}}).front();
    check(link.id == 1 && link.gap == 2 && link.point == 3, "inclusive gate after gap");
    for (int i = 0; i < 3; ++i) tracker.update({});
    const auto fresh = tracker.update({{9, 1}}).front();
    check(fresh.id == 2 && fresh.gap == 0 && fresh.point == 1, "expired ID reused");
    check(tracker.update({{10.00001, 1}}).front().id == 3, "speed gate violated");

    Tracker reversal(2, 0);
    reversal.update({{10, 1}});
    reversal.update({{12, 1}});
    check(reversal.update({{10, 1}}).front().id == 2, "birth on implausible reversal");
    reversal.update({});
    check(reversal.update({{10, 1}}).front().id == 3, "zero-gap expiry");
}

void check_capacity() {
    // At frame 13 there are 416 live tracks. The first 32 return just in time.
    Tracker tracker(0.01, 12);
    for (unsigned frame = 0; frame < 26; ++frame) {
        std::vector<Detection> detections;
        for (unsigned i = 0; i < 32; ++i) {
            detections.push_back({static_cast<double>((frame % 13) * 32 + i), 0.2});
        }
        const auto links = tracker.update(detections);
        for (std::size_t i = 0; i < links.size(); ++i) {
            check(links[i].id == (frame % 13) * 32 + i + 1, "capacity or birth order");
            check(links[i].point == 1 + frame / 13 &&
                  links[i].gap == (frame < 13 ? 0u : 12u), "maximum gap");
        }
    }
}

template<class F>
void rejects(F action) {
    try {
        action();
    } catch (const std::invalid_argument&) {
        return;
    }
    throw std::runtime_error("invalid input accepted");
}

void check_validation() {
    const double nan = std::numeric_limits<double>::quiet_NaN();
    const double inf = std::numeric_limits<double>::infinity();
    for (double step : {0.0, 0.009, 32768.1, nan, inf}) {
        rejects([&] { Tracker invalid(step, 0); });
    }
    rejects([] { Tracker invalid(1.0, 13); });
    Tracker tracker(32768, 0);
    tracker.update({{0, 1}});
    for (Detection bad : std::vector<Detection>{{-1, 1}, {32769, 1}, {nan, 1}, {inf, 1},
                                                 {1, 0}, {1, -0.1}, {1, nan}, {1, inf}}) {
        rejects([&] { tracker.update({{3, 1}, bad}); });
    }
    rejects([&] { tracker.update(std::vector<Detection>(33, {1, 1})); });
    const Association link = tracker.update({{32768, 1}}).front();
    check(link.id == 1 && link.point == 2 && link.gap == 0, "invalid frame changed state");
}

}  // namespace

int main() {
    try {
        for (double phase : {0.0, 0.25, 0.5}) {
            for (int missing : {-1, 0, 1, 99}) {
                for (double speed : {0.1, 0.625, 1.25}) {
                    check_crossing(speed, phase, false, missing);
                }
                for (double speed : {0.5, 1.0}) {
                    check_crossing(speed, phase, true, missing);
                }
            }
        }
        check_assignment();
        check_lifetime();
        check_capacity();
        check_validation();
        std::cout << "Tracker tests passed, including 60 crossing cases\n";
    } catch (const std::exception& error) {
        std::cerr << "Tracker test failed: " << error.what() << '\n';
        return 1;
    }
}
