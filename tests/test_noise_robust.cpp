#include "noise_robust.hpp"

#include <algorithm>
#include <cmath>
#include <iostream>
#include <limits>
#include <random>
#include <stdexcept>

namespace {
using sweepglass::RobustNoise;
using Grid = std::vector<std::vector<double>>;

void check(bool ok, const char* what) {
    if (!ok) throw std::runtime_error(what);
}

template<class Error, class Fn> void reject(Fn op) {
    try { op(); } catch (const Error&) { return; }
    throw std::runtime_error("invalid robust noise operation accepted");
}

// Independent batch oracle. Allocate lengths by cycling through group
// numbers, then integrate consecutive frames in each group. Find the two
// central values by rank, including ties, without sorting the column.
std::vector<double> reference(const Grid& data, unsigned window) {
    const auto groups = std::min<std::size_t>(data.size(), 31);
    std::vector<std::size_t> lengths(groups);
    for (std::size_t i = 0; i < data.size(); ++i) ++lengths[i % groups];
    std::vector<double> result(data.front().size());
    for (std::size_t k = 0; k < result.size(); ++k) {
        const long double scale = (k == 0 || k + 1 == result.size()) ? window / 2.L : window / 4.L;
        std::vector<long double> means;
        std::size_t frame = 0;
        for (auto count : lengths) {
            long double sum = 0;
            for (std::size_t i = 0; i < count; ++i) {
                const auto amplitude = data[frame++][k];
                sum += static_cast<long double>(amplitude) * amplitude;
            }
            means.push_back(scale * scale * sum / count);
        }
        const auto rank = [&](std::size_t r) {
            for (const auto x : means) {
                std::size_t less = 0, equal = 0;
                for (const auto y : means) {
                    if (y < x) ++less;
                    if (y == x) ++equal;
                }
                if (less <= r && r < less + equal) return x;
            }
            throw std::runtime_error("invalid reference median");
        };
        result[k] = static_cast<double>((rank((groups - 1) / 2) + rank(groups / 2)) / 2);
    }
    return result;
}

void oracle() {
    std::mt19937 generator(5017);
    std::uniform_real_distribution<double> unit(0, 1);
    for (unsigned frames = 1; frames <= 125; ++frames) {
        const unsigned window = frames % 2 ? 16 : 32;
        RobustNoise profile(64, window, frames);
        Grid data(frames, std::vector<double>(33));
        for (auto& row : data) {
            for (double& x : row) x = unit(generator);
            row[1] = .375;  // Exact ties.
            row[2] = std::nextafter(1., row[0] < .5 ? 0. : 2.);
            row[3] = 0;
            profile.observe(row);
        }
        const auto expected = reference(data, window);
        const auto result = profile.raw_power();
        check(result.size() == expected.size(), "wrong number of bins");
        for (std::size_t k = 0; k < result.size(); ++k) {
            check(std::abs(result[k] - expected[k]) <= 4e-15 * std::abs(expected[k]),
                  "batch median mismatch");
        }
        check(profile.raw_power() == result, "non-repeatable readout");
    }
}

void boundaries() {
    std::vector<double> row(9);
    RobustNoise split(16, 16, 32);
    // Two frames in the first block, then 15 zero and 15 high blocks.
    // The first block's mean power must be the median.
    for (unsigned i = 0; i < 32; ++i) {
        row[0] = row[4] = row[8] = (i == 1 || i >= 17) ? 1 : 0;
        split.observe(row);
    }
    const auto result = split.raw_power();
    check(result[0] == 32 && result[4] == 8 && result[8] == 32, "first remainder block");

    RobustNoise even(16, 16, 4);
    for (double a : {1., .25, 0., .5}) {
        row[4] = a;
        even.observe(row);
    }
    check(even.raw_power()[4] == 2.5, "even median averages powers");

    RobustNoise outliers(16, 16, 93);
    for (unsigned i = 0; i < 93; ++i) {
        row[1] = i < 45 ? 1 : .25;
        row[2] = i >= 45 ? 1 : .25;
        row[3] = i == 92 ? .5 : .25;
        outliers.observe(row);
    }
    const auto quiet = outliers.raw_power();
    check(quiet[1] == 1 && quiet[2] == 16 && quiet[3] == 1, "per-bin contamination");
}

void numeric_limits() {
    RobustNoise profile(16, 16, 2);
    std::vector<double> row(9);
    row[1] = std::sqrt(std::numeric_limits<double>::max()) / 4;
    row[2] = std::ldexp(1., -539);
    profile.observe(row);
    profile.observe(row);
    const auto values = profile.raw_power();
    check(std::isfinite(values[1]) && values[1] == (row[1] * 4) * (row[1] * 4), "median overflow");
    check(values[2] == std::numeric_limits<double>::denorm_min(), "tiny mean underflow");

    RobustNoise full(65536, 65536, 31);
    row.assign(32769, 0);
    for (unsigned i = 0; i < 31; ++i) {
        std::fill(row.begin(), row.end(), static_cast<double>((i * 17) % 31) / 32);
        full.observe(row);
    }
    const auto grid = full.raw_power();
    const double median = 15 * 512;
    check(grid.size() == 32769 && grid.front() == 4 * median * median &&
          grid.back() == grid.front() && grid[12000] == median * median, "largest grid");
}

void validation() {
    constexpr auto huge = std::numeric_limits<std::uint64_t>::max();
    check(RobustNoise::blocks(0) == 0 && RobustNoise::blocks(1) == 1 &&
          RobustNoise::blocks(30) == 30 && RobustNoise::blocks(31) == 31 &&
          RobustNoise::blocks(32) == 31 && RobustNoise::blocks(huge) == 31, "block limit");
    reject<std::invalid_argument>([] { RobustNoise profile(16, 16, 0); });
    reject<std::invalid_argument>([] { RobustNoise profile(17, 16, 1); });
    reject<std::invalid_argument>([] { RobustNoise profile(16, 32, 1); });
    reject<std::invalid_argument>([] { RobustNoise profile(16, 0, 1); });
    RobustNoise long_run(16, 16, huge);
    const std::vector<double> ones(9, 1);
    for (unsigned i = 0; i < 100; ++i) long_run.observe(ones);
    reject<std::logic_error>([&] { long_run.raw_power(); });

    RobustNoise profile(16, 16, 2);
    reject<std::logic_error>([&] { profile.raw_power(); });
    profile.observe(ones);
    reject<std::logic_error>([&] { profile.raw_power(); });
    reject<std::invalid_argument>([&] { profile.observe(std::vector<double>(8)); });
    auto bad = ones;
    for (double x : {-1., std::numeric_limits<double>::quiet_NaN(),
                     std::numeric_limits<double>::infinity()}) {
        bad.back() = x;
        reject<std::invalid_argument>([&] { profile.observe(bad); });
    }
    profile.observe(std::vector<double>(9, 0));
    reject<std::logic_error>([&] { profile.observe(ones); });
    check(profile.raw_power()[0] == 32, "rejected observation changed result");
}
}  // namespace

int main() {
    validation();
    boundaries();
    oracle();
    numeric_limits();
    std::cout << "Robust noise tests passed\n";
}
