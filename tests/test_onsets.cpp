#include "onsets.hpp"

#include <algorithm>
#include <cmath>
#include <iostream>
#include <limits>
#include <random>
#include <stdexcept>
#include <vector>

namespace {

using sweepglass::Flux;
using sweepglass::Onset;
using sweepglass::OnsetPicker;
using Levels = std::vector<double>;

void check(bool pass, const char* message) {
    if (!pass) throw std::runtime_error(message);
}

Flux sample(double rise, std::size_t i) {
    return {rise, static_cast<double>(i % 17) / 16, static_cast<unsigned>(i % 129)};
}

void verify(const std::optional<Onset>& actual, const Levels& levels, std::size_t expected) {
    if (expected == levels.size()) {
        check(!actual, "unexpected onset");
        return;
    }
    check(actual && actual->frame == expected + 1, "wrong onset frame");
    const auto flux = sample(levels[expected], expected);
    check(actual->flux.rise == flux.rise && actual->flux.fall == flux.fall &&
          actual->flux.rise_bin == flux.rise_bin, "changed winning flux");
}

// Offline oracle. max_element visits the entire clipped neighborhood and
// returns the first occurrence in input order, independent of stream history.
void compare(const Levels& levels, unsigned radius, double threshold) {
    OnsetPicker picker(threshold, radius);
    const auto n = levels.size();
    const auto winner = [&](std::size_t i) {
        if (!(levels[i] > 0) || 20 * std::log10(levels[i]) < threshold) return false;
        const auto first = i > radius ? i - radius : 0;
        const auto end = std::min(n, i + radius + 1);
        return std::max_element(levels.data() + first, levels.data() + end) == levels.data() + i;
    };
    for (std::size_t i = 0; i < n; ++i) {
        const auto actual = picker.update(sample(levels[i], i));
        const auto expected = i >= radius && winner(i - radius) ? i - radius : n;
        verify(actual, levels, expected);
    }
    for (auto i = n > radius ? n - radius : 0; i < n; ++i) {
        if (winner(i)) verify(picker.finish(), levels, i);
    }
    check(!picker.finish() && !picker.finish(), "repeated EOF emitted another candidate");
}

void check_exhaustive() {
    std::size_t cases = 0, sequences = 1;
    for (unsigned n = 0; n <= 8; ++n, sequences *= 3) {
        Levels levels(n);
        for (std::size_t code = 0; code < sequences; ++code) {
            auto word = code;
            for (auto& x : levels) {
                x = static_cast<double>(word % 3) * 0.5;
                word /= 3;
            }
            for (unsigned radius : {0u, 1u, 2u, 4u, 9u}) {
                for (double threshold : {-240., 0.}) {
                    compare(levels, radius, threshold);
                    ++cases;
                }
            }
        }
    }
    std::cout << "Onsets: " << cases << " exhaustive stream comparisons\n";
}

void check_random() {
    std::mt19937 rng(9301);
    std::uniform_int_distribution<unsigned> length(1, 480), radius(0, 512), level(0, 17);
    for (unsigned t = 0; t < 1024; ++t) {
        Levels x(length(rng));
        for (double& a : x) a = level(rng) / 16.0;
        const auto r = t % 2 ? radius(rng) : radius(rng) % 12;
        compare(x, r, -static_cast<double>(level(rng)));
    }
}

void check_boundaries() {
    compare({}, 4096, 0);
    compare({0.5}, 4096, -12);
    compare({0.75, 0.25, 0.75, 0, 0.75, 1}, 2, -30);
    compare({1, 0.5, 0.25, 1, 1, 1, 1, 1, 0, 0, 1}, 2, -60);
    compare({0, 0.999e-12, 1e-12, 0, 1.0, 1.25}, 0, -240);
    const double a = 0.3141592653589793;
    const double exact = 20 * std::log10(a);
    compare({a, 0, a}, 1, exact);
    compare({a, 0, a}, 1, std::nextafter(exact, 0.0));
    compare({1e-11, std::nextafter(1e-11, 1.0)}, 1, -240);
    OnsetPicker picker(exact, 0);
    const auto first = picker.update({a, 0.5, 12});
    check(first && first->frame == 1 && first->flux.rise == a, "inclusive threshold");
    check(!picker.update({0, 1, 77}), "fall-only change");
}

void check_long_stream() {
    // Fill every slot repeatedly. A new winner arrives exactly one frame
    // outside the previous winner's radius. The last cycle ends early.
    constexpr unsigned radius = 4096, period = radius + 1, cycles = 512;
    OnsetPicker picker(-240, radius);
    for (unsigned i = 0; i < cycles * period + 123; ++i) {
        const unsigned j = i % period;
        const double rise = static_cast<double>(period - j) / period;
        const auto hit = picker.update(sample(rise, i));
        if (j == radius) {
            check(hit && hit->frame == i - radius + 1 && hit->flux.rise == 1,
                  "long-stream peak or latency");
        } else {
            check(!hit, "spurious long-stream onset");
        }
    }
    const auto last = picker.finish();
    check(last && last->frame == cycles * period + 1 && !picker.finish(), "short final cycle");
}

template<class Error, class Function>
void rejects(Function fn) {
    try {
        fn();
    } catch (const Error&) {
        return;
    }
    throw std::runtime_error("invalid picker input accepted");
}

void check_validation() {
    const double nan = std::numeric_limits<double>::quiet_NaN();
    const double infinity = std::numeric_limits<double>::infinity();
    for (double threshold : {-240.1, 0.1, nan, infinity}) {
        rejects<std::invalid_argument>([&] { OnsetPicker invalid(threshold, 0); });
    }
    for (unsigned radius : {4097u, std::numeric_limits<unsigned>::max()}) {
        rejects<std::invalid_argument>([&] { OnsetPicker invalid(0, radius); });
    }
    OnsetPicker picker(-12);
    check(!picker.update({0.5, 0, 8}), "default latency");
    for (double x : {-0.1, nan, infinity}) {
        rejects<std::invalid_argument>([&] { picker.update({x, 0, 0}); });
        rejects<std::invalid_argument>([&] { picker.update({1, x, 0}); });
    }
    check(!picker.update({0, 0, 0}), "rejected frame changed timing");
    const auto first = picker.update({0.5, 0, 9});
    check(first && first->frame == 1 && first->flux.rise_bin == 8, "inclusive equal edge");
    check(!picker.finish(), "equal edge emitted twice");
    rejects<std::logic_error>([&] { picker.update({1, 0, 1}); });
    OnsetPicker short_clip(-120, 4096);
    short_clip.update({1, 0, 4});
    check(short_clip.finish().has_value(), "missing EOF onset");
    rejects<std::logic_error>([&] { short_clip.update({1, 0, 1}); });
}

}  // namespace

int main() {
    try {
        check_boundaries();
        check_validation();
        check_exhaustive();
        check_random();
        check_long_stream();
        std::cout << "Onset tests passed\n";
    } catch (const std::exception& error) {
        std::cerr << "Onset test failed: " << error.what() << '\n';
        return 1;
    }
}
