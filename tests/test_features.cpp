#include "features.hpp"
#include "spectrum.hpp"

#include <algorithm>
#include <cmath>
#include <iostream>
#include <random>
#include <stdexcept>
#include <vector>

namespace {

using sweepglass::Features;
using sweepglass::features;
using sweepglass::Spectrum;
const double pi = std::acos(-1.0);

void check(bool passed, const char* message) {
    if (!passed) {
        throw std::runtime_error(message);
    }
}

void near(double actual, double expected, const char* message, double tolerance = 1e-12) {
    check(std::abs(actual - expected) <= tolerance, message);
}

void check_empty(const Features& f) {
    check(f.band_power == 0.0 && !f.centroid_hz && !f.bandwidth_hz &&
          !f.rolloff_hz && !f.flatness, "zero power must leave descriptors empty");
}

void check_silence_and_padding() {
    Spectrum spectrum(16);
    std::vector<double> frame(16);
    const auto silent = features(frame, 16, spectrum.analyze(frame), 8000, 0, 8);
    check_empty(silent);
    check(silent.rms == 0.0 && silent.peak == 0.0, "silent levels");
    const auto empty = features(frame, 0, spectrum.analyze(frame), 8000, 0, 8);
    check_empty(empty);
    check(empty.rms == 0.0 && empty.peak == 0.0, "empty levels");

    frame[0] = -0.75;  // The first Hann coefficient vanishes.
    const auto first = features(frame, 1, spectrum.analyze(frame), 8000, 0, 8);
    check_empty(first);
    check(first.rms == 0.75 && first.peak == 0.75, "one valid sample");
    frame[1] = 0.5;
    frame[2] = 0.25;
    const auto partial = features(frame, 3, spectrum.analyze(frame), 8000, 0, 8);
    near(partial.rms, std::sqrt(7.0 / 24.0), "padding excluded from RMS");
    near(partial.peak, 0.75, "absolute peak");
    check(partial.band_power > 0.0, "partial frame spectrum");
}

void check_tones() {
    constexpr std::size_t n = 64;
    constexpr double a = 0.625;
    Spectrum spectrum(n);
    std::vector<double> frame(n);
    for (const bool nyquist : {false, true}) {
        for (std::size_t i = 0; i < n; ++i) {
            frame[i] = nyquist && i % 2 ? -a : a;
        }
        const auto& bins = spectrum.analyze(frame);
        const auto f = features(frame, n, bins, 6400, nyquist ? 31 : 0, nyquist ? 32 : 1);
        near(f.rms, a, "endpoint RMS");
        near(f.peak, a, "endpoint peak");
        near(f.band_power, a * a, "endpoint power");
        near(f.centroid_hz.value(), nyquist ? 3200.0 - 100.0 / 3 : 100.0 / 3,
             "endpoint centroid");
        near(f.bandwidth_hz.value(), 100.0 * std::sqrt(2.0) / 3, "endpoint width");
        near(f.rolloff_hz.value(), nyquist ? 3200.0 : 100.0, "endpoint rolloff");
        near(f.flatness.value(), 2.0 * std::sqrt(2.0) / 3, "endpoint flatness");
    }
    for (std::size_t i = 0; i < n; ++i) {
        frame[i] = a * std::cos(2.0 * pi * 9.0 * static_cast<double>(i) / n);
    }
    const auto tone = features(frame, n, spectrum.analyze(frame), 6400, 8, 10);
    near(tone.band_power, a * a / 2, "interior power");
    near(tone.centroid_hz.value(), 900.0, "interior centroid");
    near(tone.bandwidth_hz.value(), 100.0 / std::sqrt(3.0), "interior width");
    near(tone.rolloff_hz.value(), 1000.0, "interior rolloff");
    near(tone.flatness.value(), std::cbrt(0.5), "interior flatness");
}

void check_fixtures() {
    // Relative powers 1,16,1,1,1 reach exactly 85% at the second bin.
    const std::vector<double> frame(16, -0.5);
    std::vector<double> bins(9, 1.0);
    std::fill(bins.begin() + 2, bins.begin() + 7, 0.125);
    bins[3] = 0.5;
    const auto cropped = features(frame, 16, bins, 1600, 2, 6);
    near(cropped.band_power, 5.0 / 48, "cropped power");
    near(cropped.centroid_hz.value(), 325.0, "cropped centroid");
    near(cropped.bandwidth_hz.value(), 25.0 * std::sqrt(11.0), "cropped width");
    near(cropped.rolloff_hz.value(), 300.0, "exact 85% boundary");
    near(cropped.flatness.value(), std::pow(16.0, 0.2) / 4.0, "cropped flatness");

    const auto single = features(frame, 16, bins, 1600, 3, 3);
    near(single.band_power, 1.0 / 12, "single bin power");
    near(single.centroid_hz.value(), 300.0, "single bin centroid");
    near(single.bandwidth_hz.value(), 0.0, "single bin width");
    near(single.rolloff_hz.value(), 300.0, "single bin rolloff");
    near(single.flatness.value(), 1.0, "single bin flatness");

    bins[4] = 0.0;
    const auto hole = features(frame, 16, bins, 1600, 2, 6);
    check(hole.flatness.value() == 0.0, "exact zero bin");
    const auto blank = features(frame, 16, bins, 1600, 4, 4);
    check_empty(blank);
    check(blank.rms == 0.5 && blank.peak == 0.5, "time levels independent of band");
    bins[4] = 1e-200;
    const auto quiet = features(frame, 16, bins, 1600, 3, 4);
    near(quiet.flatness.value() / 4e-200, 1.0, "positive underflow-scale bin");
}

void check_narrow_band() {
    const std::vector<double> frame(65536);
    std::vector<double> bins(32769);
    bins[32766] = 1.0;
    bins[32767] = 1e-8;
    const auto narrow = features(frame, frame.size(), bins, 131072, 32766, 32767);
    near(narrow.centroid_hz.value(), 65532.0, "high centroid");
    near(narrow.bandwidth_hz.value(), 2e-8, "narrow bandwidth", 1e-20);
    near(narrow.rolloff_hz.value(), 65532.0, "high rolloff");
}

void check_parseval() {
    std::mt19937 rng(879);
    std::uniform_real_distribution<double> uniform(-1.0, 1.0);
    double worst = 0.0;
    for (std::size_t n = 16; n <= 65536; n *= 2) {
        Spectrum spectrum(n);
        for (std::size_t valid : {n, n / 3}) {
            std::vector<double> frame(n);
            long double energy = 0.0L;
            long double normalization = 0.0L;
            for (std::size_t i = 0; i < n; ++i) {
                if (i < valid) {
                    frame[i] = uniform(rng);
                }
                const long double s = std::sin(std::acos(-1.0L) * i / n);
                const long double w = s * s;
                energy += w * w * frame[i] * frame[i];
                normalization += w * w;
            }
            const auto full = features(frame, valid, spectrum.analyze(frame), 48000, 0, n / 2);
            const double expected = static_cast<double>(energy / normalization);
            near(full.band_power, expected, "full-band Parseval normalization", 2e-14);
            worst = std::max(worst, std::abs(full.band_power - expected));
        }
    }
    std::cout << "Hann power: 26 full and padded frames, max absolute error " << worst << '\n';
}

void check_invalid() {
    const std::vector<double> frame(16);
    const std::vector<double> bins(9);
    const auto rejected = [&](std::size_t valid, unsigned rate, std::size_t lo, std::size_t hi) {
        try {
            features(frame, valid, bins, rate, lo, hi);
        } catch (const std::invalid_argument&) {
            return true;
        }
        return false;
    };
    check(rejected(17, 8000, 0, 8) && rejected(16, 0, 0, 8) &&
          rejected(16, 8000, 5, 4) && rejected(16, 8000, 0, 9), "bad arguments accepted");
}

}  // namespace

int main() {
    try {
        check_silence_and_padding();
        check_tones();
        check_fixtures();
        check_narrow_band();
        check_parseval();
        check_invalid();
        std::cout << "Feature tests passed\n";
    } catch (const std::exception& error) {
        std::cerr << "Feature test failed: " << error.what() << '\n';
        return 1;
    }
}
