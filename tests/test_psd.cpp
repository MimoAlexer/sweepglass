#include "psd.hpp"

#include <algorithm>
#include <cmath>
#include <iostream>
#include <limits>
#include <random>
#include <stdexcept>
#include <vector>

namespace {

using sweepglass::Welch;

void check(bool pass, const char* message) {
    if (!pass) throw std::runtime_error(message);
}

void near(double actual, double expected, const char* message, double tolerance = 2e-14) {
    check(std::abs(actual - expected) <= tolerance, message);
}

void check_tones() {
    // A constant or alternating ±0.75 signal places a 0.75 amplitude at
    // its endpoint and at the adjacent bin after one-sided Hann scaling.
    for (const unsigned endpoint : {0u, 8u}) {
        Welch spectrum(16, 16000, 0, 8);
        std::vector<double> bins(9);
        const unsigned neighbor = endpoint == 0 ? 1 : 7;
        bins[endpoint] = bins[neighbor] = 0.75;
        spectrum.update(bins);
        const auto main = spectrum.at(endpoint);
        const auto adjacent = spectrum.at(neighbor);
        near(main.mean_power, 0.375, "endpoint mean square");
        near(adjacent.mean_power, 0.1875, "neighbor mean square");
        near(main.psd_per_hz, 0.375 / 1000, "endpoint density");
        near((main.psd_per_hz + adjacent.psd_per_hz) * 1000, 0.75 * 0.75,
             "endpoint total power");
        check(main.max_amplitude == 0.75 && main.max_frame == 0, "endpoint maximum");
    }
    Welch interior(16, 44100, 2, 4);
    std::vector<double> bins(9);
    bins[3] = 0.75;
    bins[2] = bins[4] = 0.375;
    interior.update(bins);
    near(interior.at(2).mean_power, 0.046875, "crop lower edge is interior");
    near(interior.at(4).mean_power, 0.046875, "crop upper edge is interior");
    near(interior.at(3).mean_power, 0.1875, "tone center");
    near(interior.at(3).psd_dbfs_hz, 10 * std::log10(0.1875 * 16 / 44100),
         "nonintegral bin width in dB");
}

void check_frames() {
    Welch spectrum(32, 48000, 11, 12);
    std::vector<double> bins(17);
    for (double value : {0.0, 0.25, 0.75, 0.5, 0.75}) {
        bins[11] = value;
        spectrum.update(bins);
    }
    const auto peak = spectrum.at(11);
    check(spectrum.frames() == 5 && peak.max_amplitude == 0.75 && peak.max_frame == 2,
          "earliest maximum or frame count");
    near(peak.mean_power, 1.4375 / 15, "mean must include quiet frames");
    const auto zero = spectrum.at(12);
    check(zero.mean_power == 0 && zero.psd_per_hz == 0 &&
          std::isinf(zero.psd_dbfs_hz) && zero.psd_dbfs_hz < 0 &&
          zero.max_frame == 0 && zero.max_amplitude == 0, "silent bin");
}

void check_dynamic_range() {
    Welch spectrum(16, 1, 2, 3);
    std::vector<double> bins(9);
    bins[2] = 1.0;
    bins[3] = 1e-150;
    spectrum.update(bins);
    constexpr unsigned quiet_frames = 262144;
    bins[2] = 2e-10;
    for (unsigned i = 0; i < quiet_frames; ++i) spectrum.update(bins);
    const double expected = (1 + quiet_frames * 4e-20) / (3.0 * (1 + quiet_frames));
    near(spectrum.at(2).mean_power / expected, 1.0, "small powers lost", 5e-16);
    const auto quiet = spectrum.at(3);
    near(quiet.psd_per_hz / (16e-300 / 3), 1.0, "tiny positive density");
    near(quiet.psd_dbfs_hz, 10 * std::log10(16e-300 / 3), "unexpected noise floor", 1e-11);
}

void check_direct_dft() {
    // Independent periodograms from overlapping white-noise frames. Work
    // from unnormalized DFT coefficients and the measured window energy.
    constexpr unsigned n = 128, hop = 32, rate = 44100, count = 67;
    std::mt19937 rng(8049);
    std::uniform_real_distribution<double> noise(-1.0, 1.0);
    std::vector<double> audio(n + (count - 1) * hop);
    for (auto& x : audio) x = noise(rng);
    const long double pi = std::acos(-1.0L);
    std::vector<long double> window(n), density(n / 2 + 1);
    long double gain = 0, energy = 0;
    for (unsigned i = 0; i < n; ++i) {
        const long double s = std::sin(pi * i / n);
        window[i] = s * s;
        gain += window[i];
        energy += window[i] * window[i];
    }
    Welch all(n, rate, 0, n / 2);
    Welch cropped(n, rate, 5, 24);
    std::vector<double> amplitudes(n / 2 + 1);
    long double time_power = 0;
    for (unsigned f = 0; f < count; ++f) {
        for (unsigned i = 0; i < n; ++i) {
            const long double x = audio[f * hop + i] * window[i];
            time_power += x * x / energy;
        }
        for (unsigned k = 0; k <= n / 2; ++k) {
            long double re = 0, im = 0;
            for (unsigned i = 0; i < n; ++i) {
                const long double x = audio[f * hop + i] * window[i];
                const long double angle = 2 * pi * k * i / n;
                re += x * std::cos(angle);
                im -= x * std::sin(angle);
            }
            const unsigned factor = (k == 0 || k == n / 2) ? 1 : 2;
            amplitudes[k] = static_cast<double>(factor * std::hypot(re, im) / gain);
            density[k] += factor * (re * re + im * im) / (rate * energy);
        }
        all.update(amplitudes);
        cropped.update(amplitudes);
    }
    double integrated = 0, worst = 0;
    for (unsigned k = 0; k <= n / 2; ++k) {
        const auto bin = all.at(k);
        const double expected = static_cast<double>(density[k] / count);
        near(bin.psd_per_hz / expected, 1.0, "direct periodogram");
        worst = std::max(worst, std::abs(bin.psd_per_hz / expected - 1.0));
        integrated += bin.psd_per_hz * rate / n;
        if (k >= 5 && k <= 24) {
            const auto subset = cropped.at(k);
            check(subset.psd_per_hz == bin.psd_per_hz && subset.max_frame == bin.max_frame &&
                  subset.max_amplitude == bin.max_amplitude, "crop changed absolute-bin data");
        }
    }
    near(integrated, static_cast<double>(time_power / count), "integrated noise power");
    std::cout << "Welch: 67 direct periodograms, max relative density error " << worst << '\n';
}

template<class Exception, class F>
void rejects(F fn) {
    try {
        fn();
    } catch (const Exception&) {
        return;
    }
    throw std::runtime_error("invalid argument accepted");
}

void check_validation() {
    for (unsigned fft : {0u, 8u, 17u, 131072u}) {
        rejects<std::invalid_argument>([&] { Welch invalid(fft, 1, 0, 0); });
    }
    rejects<std::invalid_argument>([] { Welch invalid(16, 0, 0, 8); });
    rejects<std::invalid_argument>([] { Welch invalid(16, 44100, 4, 3); });
    rejects<std::invalid_argument>([] { Welch invalid(16, 44100, 0, 9); });
    Welch single(65536, 48000, 32768, 32768);
    single.update(std::vector<double>(32769, 0.5));
    near(single.at(32768).mean_power, 1.0 / 6, "largest transform Nyquist");
    Welch selected(16, 44100, 2, 4);
    rejects<std::logic_error>([&] { selected.at(3); });
    rejects<std::invalid_argument>([&] { selected.update(std::vector<double>(8)); });
    selected.update(std::vector<double>(9, 0.25));
    rejects<std::out_of_range>([&] { selected.at(1); });
    rejects<std::out_of_range>([&] { selected.at(5); });
    std::vector<double> bins(9, 0.9);
    for (double bad : {-1.0, std::numeric_limits<double>::quiet_NaN(),
                       std::numeric_limits<double>::infinity()}) {
        bins[4] = bad;
        rejects<std::invalid_argument>([&] { selected.update(bins); });
    }
    check(selected.frames() == 1 && selected.at(2).max_amplitude == 0.25,
          "rejected input changed state");
}

}  // namespace

int main() {
    try {
        check_tones();
        check_frames();
        check_dynamic_range();
        check_direct_dft();
        check_validation();
        std::cout << "Welch tests passed\n";
    } catch (const std::exception& error) {
        std::cerr << "Welch test failed: " << error.what() << '\n';
        return 1;
    }
}
