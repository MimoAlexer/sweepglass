#include "stereo.hpp"

#include <algorithm>
#include <cmath>
#include <future>
#include <iostream>
#include <limits>
#include <random>
#include <stdexcept>
#include <vector>

namespace {

using sweepglass::stereo_features;

void check(bool pass, const char* message) {
    if (!pass) throw std::runtime_error(message);
}

void near(double actual, double expected, const char* message) {
    check(std::abs(actual - expected) <= 2e-14, message);
}

void check_basics() {
    const std::vector<double> silence(4);
    const std::vector<double> x{1, 0, -1, 0};
    const auto silent = stereo_features(silence, silence, 4);
    check(!silent.correlation && !silent.side_fraction, "silence ratios");
    check(silent.left_rms == 0 && silent.right_rms == 0 &&
          silent.mid_rms == 0 && silent.side_rms == 0, "silence levels");
    const auto same = stereo_features(x, x, 4);
    near(same.correlation.value(), 1, "identical channels");
    near(same.mid_rms, std::sqrt(0.5), "identical mid");
    check(same.side_rms == 0 && same.side_fraction.value() == 0, "identical side");
    const auto inverted = stereo_features(x, {-1, 0, 1, 0}, 4);
    near(inverted.correlation.value(), -1, "opposite channels");
    near(inverted.side_rms, std::sqrt(0.5), "opposite side");
    check(inverted.mid_rms == 0 && inverted.side_fraction.value() == 1, "mono null");
    const auto quarter = stereo_features(x, {0, 1, 0, -1}, 4);
    near(quarter.correlation.value(), 0, "orthogonal channels");
    near(quarter.side_fraction.value(), 0.5, "orthogonal side power");
    near(quarter.mid_rms, 0.5, "orthogonal mid");
    near(quarter.side_rms, 0.5, "orthogonal side");
    const auto one = stereo_features(x, silence, 4);
    check(!one.correlation && one.side_fraction.value() == 0.5, "one silent channel");
    const auto dc = stereo_features(std::vector<double>(4, 0.3), x, 4);
    check(!dc.correlation, "constant channel");
    near(dc.left_rms, 0.3, "include DC in raw RMS");
    const auto offset = stereo_features({0.25, 0.75}, {0.75, 0.25}, 2);
    near(offset.correlation.value(), -1.0, "opposed AC under shared DC");
    near(offset.side_fraction.value(), 0.2, "side power includes DC");
}

void check_boundaries() {
    const double nan = std::numeric_limits<double>::quiet_NaN();
    const auto padded = stereo_features({0.75, -0.75, nan}, {0.25, -0.25, 1}, 2);
    near(padded.left_rms, 0.75, "padded left");
    near(padded.right_rms, 0.25, "padded right");
    near(padded.mid_rms, 0.5, "padded mid");
    near(padded.side_rms, 0.25, "padded side");
    near(padded.correlation.value(), 1.0, "padding excluded from correlation");
    near(padded.side_fraction.value(), 0.2, "padding excluded from power");
    const auto empty = stereo_features({}, {}, 0);
    check(!empty.correlation && !empty.side_fraction && empty.mid_rms == 0, "empty frame");
    const auto single = stereo_features({0.25}, {-0.25}, 1);
    check(!single.correlation && single.side_fraction.value() == 1, "single sample");
    for (int i = 0; i < 3; ++i) {
        try {
            if (i == 0) stereo_features({1}, {}, 1);
            if (i == 1) stereo_features({}, {1}, 1);
            if (i == 2) stereo_features({nan}, {0}, 1);
            throw std::runtime_error("malformed frame accepted");
        } catch (const std::invalid_argument&) {
        }
    }
}

double check_reference(unsigned seed) {
    std::mt19937 rng(seed);
    std::uniform_int_distribution<int> counts(-15, 15);
    double worst = 0;
    for (std::size_t n = 3; n <= 128; ++n) {
        std::vector<double> left(n), right(n);
        long double el = 0, er = 0, cross = 0;
        for (std::size_t i = 0; i < n; ++i) {
            left[i] = counts(rng) / 16.0;
            right[i] = counts(rng) / 16.0;
            el += left[i] * left[i];
            er += right[i] * right[i];
            cross += left[i] * right[i];
        }
        // All-pairs differences remove each offset without estimating a mean.
        // The common factor n cancels in the Pearson quotient.
        long double xx = 0, yy = 0, xy = 0;
        for (std::size_t i = 1; i < n; ++i) {
            for (std::size_t j = 0; j < i; ++j) {
                const long double x = left[i] - left[j], y = right[i] - right[j];
                xx += x * x;
                yy += y * y;
                xy += x * y;
            }
        }
        const auto f = stereo_features(left, right, n);
        if (xx == 0 || yy == 0) {
            check(!f.correlation, "undefined reference correlation");
        } else {
            const double corr = static_cast<double>(xy / std::sqrt(xx * yy));
            near(f.correlation.value(), corr, "pairwise Pearson reference");
            worst = std::max(worst, std::abs(f.correlation.value() - corr));
        }
        near(f.left_rms, static_cast<double>(std::sqrt(el / n)), "reference left");
        near(f.right_rms, static_cast<double>(std::sqrt(er / n)), "reference right");
        near(f.mid_rms, static_cast<double>(std::sqrt((el + er + 2 * cross) / (4 * n))),
             "reference mid");
        near(f.side_rms, static_cast<double>(std::sqrt((el + er - 2 * cross) / (4 * n))),
             "reference side");
        if (el + er > 0) {
            const double loss = static_cast<double>(0.5L - cross / (el + er));
            near(f.side_fraction.value(), loss, "reference mono power loss");
        }
    }
    return worst;
}

void check_pcm32() {
    // A one-count differential over a near-full-scale common offset. Using
    // energy subtraction for the side or variance would lose this signal.
    constexpr std::size_t n = 65536;
    constexpr double lsb = 1.0 / 2147483648.0;
    constexpr double dc = 1.0 - 4 * lsb;
    std::vector<double> left(n, dc), right(n, dc);
    left.back() += lsb;
    right.back() -= lsb;
    const auto f = stereo_features(left, right, n);
    near(f.correlation.value(), -1.0, "PCM32 correlation");
    near(f.mid_rms, dc, "PCM32 common offset");
    near(f.side_rms / (lsb / 256.0), 1.0, "PCM32 side RMS");
    const double expected = lsb * lsb / (n * dc * dc + lsb * lsb);
    near(f.side_fraction.value() / expected, 1.0, "PCM32 tiny side power");
    const auto fixed = stereo_features(std::vector<double>(n, 0.3), right, n);
    check(!fixed.correlation, "long nonbinary constant produced a correlation");
}

}  // namespace

int main() {
    try {
        check_basics();
        check_boundaries();
        check_pcm32();
        // Concurrent calls on independent frames must not share scratch state.
        auto first = std::async(std::launch::async, check_reference, 817u);
        const double other = check_reference(187u);
        const double worst = std::max(other, first.get());
        std::cout << "Stereo: 252 reference frames, max correlation error " << worst << '\n';
        std::cout << "Stereo tests passed\n";
    } catch (const std::exception& error) {
        std::cerr << "Stereo test failed: " << error.what() << '\n';
        return 1;
    }
}
