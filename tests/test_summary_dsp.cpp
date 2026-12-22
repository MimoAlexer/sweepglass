#include "features.hpp"
#include "psd.hpp"

#include <algorithm>
#include <cmath>
#include <iostream>
#include <limits>
#include <stdexcept>

namespace {
using namespace sweepglass;
using SpectrumRow = std::vector<double>;
constexpr unsigned fft = 64, rate = 44100, half = fft / 2;

void check(bool ok, const char* what) {
    if (!ok) throw std::runtime_error(what);
}

void near(double got, long double want, const char* what) {
    check(std::abs(got - want) <= 5e-15L * std::max(1.L, std::abs(want)), what);
}

template<class Error, class Fn> void reject(Fn op) {
    try { op(); } catch (const Error&) { return; }
    throw std::runtime_error("bad summary input accepted");
}

void compare(unsigned window, unsigned lo, unsigned hi) {
    // Construct a nonstationary grid including an entirely silent frame.
    std::vector<SpectrumRow> input(7, SpectrumRow(half + 1));
    Welch selected(fft, rate, lo, hi, window), unpadded(fft, rate, 0, half);
    for (std::size_t i = 0; i < input.size(); ++i) {
        for (unsigned k = 0; k <= half; ++k) {
            input[i][k] = i ? static_cast<double>((i * 31 + k * k + 3 * k) % 37) / 64 : 0;
        }
        selected.update(input[i]);
        unpadded.update(input[i]);
    }

    // Batch RMS, then mean powers in physical units for all descriptors.
    // The endpoint factor applies to power but never to RMS amplitude.
    SpectrumRow grid(half + 1, 0);
    std::vector<long double> power(half + 1);
    const long double step = static_cast<long double>(rate) / fft;
    long double total = 0, weighted = 0;
    for (unsigned k = lo; k <= hi; ++k) {
        long double squares = 0;
        for (const auto& frame : input) squares += static_cast<long double>(frame[k]) * frame[k];
        squares /= input.size();
        grid[k] = selected.rms_amplitude(k);
        near(grid[k], std::sqrt(squares), "RMS amplitude");
        check(grid[k] == unpadded.rms_amplitude(k), "crop or padding changed RMS");
        power[k] = squares * window / (3.L * fft);
        if (!k || k == half) power[k] *= 2;
        near(selected.at(k).mean_power, power[k], "averaged power");
        total += power[k];
        weighted += power[k] * k * step;
    }
    const auto mean = weighted / total;
    const auto count = hi - lo + 1;
    long double variance = 0, product = 1, cdf = 0, rolloff = -1;
    for (unsigned k = lo; k <= hi; ++k) {
        const auto distance = k * step - mean;
        variance += power[k] * distance * distance;
        product *= power[k] * count / total;
        cdf += power[k] / total;
        if (rolloff < 0 && cdf >= .85L) rolloff = k * step;
    }
    const auto f = spectral_features(grid, window, rate, lo, hi);
    check(f.rms == 0 && f.peak == 0, "time fields must be empty");
    near(f.band_power, total, "summary power");
    near(f.centroid_hz.value(), mean, "mean-power centroid");
    near(f.bandwidth_hz.value(), std::sqrt(variance / total), "mean-power bandwidth");
    near(f.rolloff_hz.value(), rolloff, "mean-power rolloff");
    near(f.flatness.value(), std::pow(product, 1.L / count), "mean-power flatness");

    const auto frame = features(SpectrumRow(window, -.625), window - 1, grid, rate, lo, hi);
    check(frame.peak == .625 && frame.rms == .625 && frame.band_power == f.band_power &&
          frame.centroid_hz == f.centroid_hz && frame.bandwidth_hz == f.bandwidth_hz &&
          frame.rolloff_hz == f.rolloff_hz && frame.flatness == f.flatness,
          "frame and spectral descriptors disagree");
}

void edge_cases() {
    Welch profile(fft, rate, 0, half, 16);
    SpectrumRow grid(half + 1);
    profile.update(grid);
    for (unsigned k = 0; k <= half; ++k) check(profile.rms_amplitude(k) == 0, "silent bin");
    const auto silent = spectral_features(grid, 16, rate, 0, half);
    check(silent.band_power == 0 && !silent.centroid_hz && !silent.bandwidth_hz &&
          !silent.rolloff_hz && !silent.flatness, "silent summary");

    // Equal level at DC and Nyquist with zero interior power.
    grid[0] = grid[half] = .5;
    const auto ends = spectral_features(grid, 16, rate, 0, half);
    near(ends.band_power, 1.L / 12, "padded endpoint power");
    near(ends.centroid_hz.value(), rate / 4.L, "endpoint centroid");
    near(ends.bandwidth_hz.value(), rate / 4.L, "endpoint bandwidth");
    check(ends.rolloff_hz == rate / 2. && ends.flatness == 0., "endpoint rolloff and hole");

    // The first two selected bins contain exactly 17 of 20 equal units.
    grid[2] = grid[4] = grid[5] = grid[6] = .125;
    grid[3] = .5;
    const auto boundary = spectral_features(grid, 16, rate, 2, 6);
    check(boundary.rolloff_hz == 3. * rate / fft, "inclusive 85 percent rolloff");
}

void precision() {
    Welch profile(16, 16000, 0, 1);
    SpectrumRow grid(9, 1);
    profile.update(grid);
    std::fill(grid.begin(), grid.end(), std::ldexp(1., -32));
    for (unsigned i = 0; i < 65536; ++i) profile.update(grid);
    const auto expected = static_cast<double>(std::sqrt((1.L + std::ldexp(1.L, -48)) / 65537));
    check(profile.rms_amplitude(0) == expected && profile.rms_amplitude(1) == expected,
          "lost quiet powers after loud frame");
    if (std::numeric_limits<long double>::min_exponent < -1400) {
        Welch quiet(16, 8000, 8, 8);
        grid[8] = 1e-200;
        quiet.update(grid);
        check(quiet.at(8).mean_power == 0 && quiet.rms_amplitude(8) == grid[8],
              "RMS rounded through binary64 power");
    }
}

void validation() {
    Welch subset(fft, rate, 2, 4, 16);
    reject<std::logic_error>([&] { subset.rms_amplitude(2); });
    const SpectrumRow grid(half + 1);
    subset.update(grid);
    reject<std::out_of_range>([&] { subset.rms_amplitude(1); });
    reject<std::out_of_range>([&] { subset.rms_amplitude(5); });
    for (unsigned window : {0u, 8u, 17u, 128u}) {
        reject<std::invalid_argument>([&] { spectral_features(grid, window, rate, 0, half); });
    }
    for (unsigned size : {0u, 1u, 5u, 18u, 65537u}) {
        reject<std::invalid_argument>([&] { spectral_features(SpectrumRow(size), 16, rate, 0, 0); });
    }
    reject<std::invalid_argument>([&] { spectral_features(grid, 16, 0, 0, half); });
    reject<std::invalid_argument>([&] { spectral_features(grid, 16, rate, 5, 4); });
    reject<std::invalid_argument>([&] { spectral_features(grid, 16, rate, 0, half + 1); });
}
}  // namespace

int main() {
    validation();
    edge_cases();
    precision();
    for (unsigned window : {16u, 32u, 64u}) {
        compare(window, 0, half);
        compare(window, 4, 27);
        compare(window, 0, 0);
        compare(window, half, half);
        compare(window, half - 2, half);
    }
    std::cout << "Spectral summary tests passed\n";
}
