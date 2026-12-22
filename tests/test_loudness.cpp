#include "loudness.hpp"

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <iostream>
#include <limits>
#include <stdexcept>
#include <vector>

namespace {
using namespace sweepglass;

void check(bool ok, const char* reason) {
    if (!ok) throw std::runtime_error(reason);
}

void plan_boundaries() {
    for (unsigned rate : {8000u, 8001u, 11025u, 44100u, 48000u, 384000u}) {
        for (std::uint64_t i = 1; i <= 50; ++i) {
            const auto end = (i * rate + 9) / 10;
            const auto exact = plan_loudness(end, rate);
            const auto before = plan_loudness(end - 1, rate);
            check(exact.history_rows == i && exact.unused_tail_samples == 0, "exact clock");
            check(before.history_rows == i - 1, "early clock");
            check(before.unused_tail_samples == end - 1 - ((i-1) * rate + 9) / 10, "unused tail");
            check(exact.momentary_blocks == (i < 4 ? 0 : i-3), "400 ms windows");
            check(exact.short_term_blocks == (i < 30 ? 0 : i-29), "3 s windows");
        }
        const auto longest = plan_loudness(std::numeric_limits<std::uint64_t>::max(), rate);
        check(!longest.summary_fits_limits && longest.unused_tail_samples < (rate + 9) / 10, "size overflow");
    }
    for (const auto rate : {0u, 7999u, 384001u}) {
        check(!plan_loudness(48000, rate).supported_rate, "invalid rate");
    }
    constexpr auto length = (LoudnessMeter::max_blocks + 3) * 800;
    const auto plan = plan_loudness(length, 8000);
    check(plan.summary_buffer_bytes == 64 * 1024 * 1024 && plan.summary_fits_limits, "64 MiB cap");
    const auto too_long = length + 800;
    check(!plan_loudness(too_long, 8000).summary_fits_limits, "future cap");
    LoudnessMeter history(8000, too_long, false);
    try {
        LoudnessMeter rejected(8000, too_long, true);
        check(false, "integrated buffer size unchecked");
    } catch (const std::length_error&) {}
}

void verify_windows() {
    constexpr unsigned rate = 11025;
    constexpr unsigned count = rate * 5 + 102;
    LoudnessMeter meter(rate, count, true), history(rate, count, false);
    KWeighting weighting(rate);
    std::vector<long double> squares;
    std::vector<long double> admitted;
    std::uint64_t ticks = 0;
    for (unsigned i = 0; i < count; ++i) {
        const double gain = i < rate ? 0.0 : i < rate*3 ? 0.5 : 0.004;
        const auto x = gain * std::sin(2 * std::acos(-1.0) * 613 * i / rate);
        const long double y = weighting.filter(x);
        squares.push_back(y * y);
        const auto tick = meter.add(x), other = history.add(x);
        check(tick.has_value() == other.has_value(), "timing differs");
        if (!tick) continue;
        check(++ticks == tick->tick && tick->end == i + 1, "incorrect endpoint");
        check(tick->momentary_lufs == other->momentary_lufs &&
              tick->short_term_lufs == other->short_term_lufs, "history differs");
        for (unsigned n : {4u, 30u}) {
            const auto& actual = n == 4 ? tick->momentary_lufs : tick->short_term_lufs;
            if (ticks < n || ticks <= 10) {
                check(!actual, "incomplete or silent window");
                continue;
            }
            const auto begin = ((ticks - n) * rate + 9) / 10;
            long double p = 0;
            for (auto j = begin; j < tick->end; ++j) p += squares[j];
            p /= tick->end - begin;
            const auto expected = 10 * std::log10(p) - 0.691L;
            check(actual && std::abs(*actual - expected) < 1e-10L, "window average");
            if (n == 4 && expected >= -70) admitted.push_back(p);
        }
    }
    const auto result = meter.result();
    check(result.absolute_blocks == admitted.size(), "absolute gate");
    long double mean = 0;
    for (auto p : admitted) mean += p / admitted.size();
    long double kept = 0;
    std::uint64_t selected = 0;
    for (auto p : admitted) {
        if (p * 10 >= mean) {
            kept += p;
            ++selected;
        }
    }
    check(selected == result.integrated_blocks && selected < admitted.size(), "relative gate");
    check(std::abs(*result.integrated_lufs - (10 * std::log10(kept / selected) - 0.691L)) < 1e-10L,
          "integrated power");
    check(!history.result().integrated_lufs, "history retained integrated data");
    check(result.integrated_lufs == meter.result().integrated_lufs, "unstable snapshot");
    try {
        meter.add(0);
        check(false, "past selection");
    } catch (const std::logic_error&) {}
    LoudnessMeter short_clip(rate, 1, true);
    try {
        short_clip.result();
        check(false, "incomplete result");
    } catch (const std::logic_error&) {}
    short_clip.add(1);
    check(!short_clip.result().integrated_lufs, "a single sample cannot define a block");
}
}  // namespace

int main() {
    plan_boundaries();
    verify_windows();
    std::cout << "Loudness clock, gates and independent sliding averages passed\n";
}
