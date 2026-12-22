#include "duration_grid.hpp"

#include <iostream>
#include <limits>
#include <stdexcept>

namespace {
using sweepglass::automatic_fft;
using sweepglass::rounded_samples;
constexpr auto max_rate = std::numeric_limits<unsigned>::max();
constexpr auto max_ns = std::numeric_limits<std::uint64_t>::max();

void check(bool ok, const char* what) {
    if (!ok) throw std::runtime_error(what);
}

void examples() {
    check(rounded_samples(25'000'000, 16000, true) == 400, "25 ms at 16 kHz");
    check(rounded_samples(25'000'000, 44100, true) == 1102, "1102.5 nearest even");
    check(rounded_samples(25'000'000, 44100, false) == 1103, "1102.5 nearest integer");
    check(rounded_samples(10'000'000, 44100, true) == 442, "odd exact sample rounds up");
    check(rounded_samples(10'000'000, 44100, false) == 441, "exact hop");
    check(rounded_samples(9'999'999, 44100, true) == 440, "just below even tie");
    check(rounded_samples(10'000'001, 44100, true) == 442, "just above even tie");
    check(rounded_samples(500'000'000, 1, false) == 1, "half sample");
    check(!rounded_samples(499'999'999, 1, false), "rounds to zero");
    check(rounded_samples(15'000'000'000, 1, true) == 16, "minimum even window");
    check(!rounded_samples(14'999'999'999, 1, true), "below minimum window");
    check(rounded_samples(65'536'999'999'999, 1, true) == 65536, "largest window duration");
    check(!rounded_samples(65'537'000'000'000, 1, true), "upper even tie");
    check(rounded_samples(65'536'499'999'999, 1, false) == 65536, "largest hop duration");
    check(!rounded_samples(65'536'500'000'000, 1, false), "upper integer tie");
    for (bool even : {false, true}) {
        check(!rounded_samples(0, max_rate, even), "zero duration");
        check(!rounded_samples(1, 0, even), "zero rate");
        check(!rounded_samples(max_ns, 1, even), "huge duration");
        check(!rounded_samples(max_ns, max_rate, even), "huge numerator");
        // Unchecked uint64_t multiplication would wrap to exactly 20 samples.
        check(!rounded_samples((std::uint64_t{1} << 63) + 10, 2'000'000'000, even), "wrapped duration");
    }
}

// Invert the rounding rule. An output k owns the half-open interval
// [k-step/2, k+step/2) in sample time. Convert each endpoint to the first
// qualifying integer nanosecond, without evaluating the input product.
void rational_intervals(unsigned rate, bool even) {
    const unsigned step = even ? 2 : 1;
    const unsigned minimum = even ? 16 : 1;
    const auto first_ns = [rate](unsigned half_samples) {
        return (half_samples * 500'000'000ULL - 1) / rate + 1;
    };
    check(!rounded_samples(first_ns(2 * minimum - step) - 1, rate, even), "below first interval");
    for (unsigned k = minimum; k <= 65536; k += step) {
        const auto first = first_ns(2 * k - step);
        const auto end = first_ns(2 * k + step);
        if (first == end) continue;  // Some widths are unreachable above 1 GHz.
        check(rounded_samples(first, rate, even) == k, "first nanosecond of interval");
        check(rounded_samples(end - 1, rate, even) == k, "last nanosecond of interval");
    }
    check(!rounded_samples(first_ns(2 * 65536 + step), rate, even), "past last interval");
}

void transform_sizes() {
    for (unsigned window = 16; window <= 65536; window += 2) {
        const auto n = automatic_fft(window);
        check((n & (n - 1)) == 0 && n >= window && n / 2 < window, "least fitting radix-2 FFT");
    }
    for (unsigned bad : {0u, 1u, 14u, 15u, 17u, 401u, 65535u, 65537u, 65538u, max_rate}) {
        try {
            automatic_fft(bad);
            throw std::runtime_error("invalid automatic FFT window accepted");
        } catch (const std::invalid_argument&) {}
    }
}
}  // namespace

int main() {
    examples();
    transform_sizes();
    for (unsigned rate : {1u, 44100u, 48000u, 192000u, 999999937u, max_rate}) {
        rational_intervals(rate, false);
        rational_intervals(rate, true);
    }
    std::cout << "Duration rounding and automatic FFT tests passed\n";
}
