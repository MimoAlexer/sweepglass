#include "meter.hpp"

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <iostream>
#include <limits>
#include <random>
#include <stdexcept>
#include <vector>

namespace {

using sweepglass::ChannelMeter;

void check(bool pass, const char* message) {
    if (!pass) throw std::runtime_error(message);
}

void near(double actual, double expected, const char* message) {
    check(std::abs(actual - expected) <= 2e-14 * std::abs(expected), message);
}

void check_basics() {
    ChannelMeter silence(16);
    const auto empty = silence.result();
    check(empty.samples == 0 && empty.rms == 0 && empty.ac_rms == 0, "empty snapshot");
    for (unsigned i = 0; i < 41; ++i) silence.add(0);
    const auto z = silence.result();
    check(z.samples == 41 && z.zero_samples == 41 && z.peak == 0 && z.peak_index == 0 &&
          z.dc_offset == 0 && z.rms == 0 && z.ac_rms == 0 && !z.longest_rail_run,
          "silent samples");

    ChannelMeter one(1);
    for (double x : {0., 0., -1., -1., -1., 0., -1., 0.}) one.add(x);
    const auto b = one.result();
    check(b.samples == 8 && b.zero_samples == 4 && b.positive_rail_samples == 4 &&
          b.negative_rail_samples == 4 && b.longest_rail_run == 3 && b.peak_index == 2,
          "one-bit rails and zeros");
    check(b.minimum == -1 && b.maximum == 0 && b.dc_offset == -0.5 && b.ac_rms == 0.5,
          "one-bit levels");
    near(b.rms, std::sqrt(0.5), "one-bit RMS");

    ChannelMeter meter(4);
    for (double x : {0.25, 0.875, -0.875, 0.875, 0.875}) meter.add(x);
    const auto before = meter.result();
    check(before.peak == 0.875 && before.peak_index == 1 && before.longest_rail_run == 2,
          "earliest equal peak, negative neighbor below rail");
    check(meter.result().rms == before.rms, "repeated snapshot");
    for (double x : {0.875, -1., -1., 0., -1., -1.}) meter.add(x);
    const auto after = meter.result();
    check(after.peak_index == 6 && after.peak == 1 && after.longest_rail_run == 3 &&
          after.positive_rail_samples == 4 && after.negative_rail_samples == 4 &&
          after.zero_samples == 1, "run across snapshots and polarity changes");
}

void check_reference() {
    std::mt19937 rng(257);
    for (unsigned bits = 1; bits <= 32; ++bits) {
        const auto scale = std::int64_t{1} << (bits - 1);
        const auto high = scale - 1;
        std::uniform_int_distribution<std::int64_t> counts(-scale, high);
        ChannelMeter meter(bits);
        std::vector<std::int64_t> codes(127);
        std::int64_t sum = 0;
        long double squares = 0, differences = 0;
        for (std::size_t i = 0; i < codes.size(); ++i) {
            auto& code = codes[i];
            code = counts(rng);
            if (i % 17 == 0) code = 0;
            if (i % 29 == 1) code = -scale;
            if (i % 31 == 2) code = high;
            meter.add(static_cast<double>(code) / static_cast<double>(scale));
            sum += code;
            squares += static_cast<long double>(code) * code;
            // The population variance equals the sum of squared pairwise
            // differences divided by n squared. Work in integer PCM units.
            for (std::size_t j = 0; j < i; ++j) {
                const long double d = code - codes[j];
                differences += d * d;
            }
        }
        const auto stats = meter.result();
        const long double n = codes.size();
        near(stats.dc_offset, static_cast<double>(sum / (n * scale)), "reference DC");
        near(stats.rms, static_cast<double>(std::sqrt(squares / n) / scale), "reference RMS");
        near(stats.ac_rms, static_cast<double>(std::sqrt(differences) / (n * scale)),
             "pairwise AC RMS");
        check(stats.minimum == -1 && stats.maximum == 1.0 - 1.0 / static_cast<double>(scale),
              "width-specific endpoints");
        const auto count = [&](std::int64_t code) {
            return static_cast<std::uint64_t>(std::count(codes.begin(), codes.end(), code));
        };
        check(stats.positive_rail_samples == count(high) &&
              stats.negative_rail_samples == count(-scale) && stats.zero_samples == count(0),
              "width-specific counters");
        std::size_t longest = 0;
        for (std::size_t i = 0; i < codes.size();) {
            std::size_t end = i + 1;
            while (end < codes.size() && codes[end] == codes[i]) ++end;
            if (codes[i] == high || codes[i] == -scale) longest = std::max(longest, end - i);
            i = end;
        }
        check(stats.longest_rail_run == longest, "grouped rail runs");
    }
}

void check_pcm32() {
    constexpr double lsb = 1.0 / 2147483648.0;
    constexpr double high = 1 - lsb;
    constexpr unsigned n = 1u << 20;
    ChannelMeter early(32), late(32), cancel(32);
    early.add(high - lsb);
    for (unsigned i = 0; i < n; ++i) {
        early.add(high);
        late.add(-1);
        cancel.add(0.75);
    }
    const auto constant = late.result();
    check(constant.ac_rms == 0 && constant.dc_offset == -1 && constant.rms == 1 &&
          constant.maximum == -1 && constant.longest_rail_run == n, "long negative DC");
    late.add(-1 + lsb);
    const auto a = early.result(), b = late.result();
    const double expected = lsb * std::sqrt(n) / (n + 1);
    near(a.ac_rms, expected, "early one-count deviation under positive DC");
    near(b.ac_rms, expected, "late one-count deviation under negative DC");
    check(a.minimum == high - lsb && a.positive_rail_samples == n && a.peak_index == 1 &&
          b.maximum == -1 + lsb && b.negative_rail_samples == n && b.peak_index == 0,
          "strict PCM32 rail equality");
    cancel.add(lsb);
    for (unsigned i = 0; i < n; ++i) cancel.add(-0.75);
    near(cancel.result().dc_offset, lsb / (2 * n + 1), "one-count net DC after cancellation");
    near(cancel.result().rms, 0.75 * std::sqrt(2.0 * n / (2 * n + 1)), "cancellation RMS");
}

void check_invalid() {
    for (unsigned bits : {0u, 33u, std::numeric_limits<unsigned>::max()}) {
        try {
            ChannelMeter meter(bits);
            throw std::runtime_error("invalid precision accepted");
        } catch (const std::invalid_argument&) {
        }
    }
    ChannelMeter meter(8);
    meter.add(-1);
    for (double x : {1.0, -1.25, 255.0 / 256.0, std::numeric_limits<double>::infinity(),
                     std::numeric_limits<double>::quiet_NaN()}) {
        try {
            meter.add(x);
            throw std::runtime_error("invalid sample accepted");
        } catch (const std::invalid_argument&) {
        }
    }
    meter.add(-1);
    const auto stats = meter.result();
    check(stats.samples == 2 && stats.longest_rail_run == 2, "invalid input changed state");
}

}  // namespace

int main() {
    try {
        check_basics();
        check_reference();
        check_pcm32();
        check_invalid();
        std::cout << "Channel meter tests passed (1 to 32 valid bits)\n";
    } catch (const std::exception& error) {
        std::cerr << "Channel meter test failed: " << error.what() << '\n';
        return 1;
    }
}
