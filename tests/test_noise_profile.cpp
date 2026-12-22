#include "noise_profile.hpp"
#include "spectrum.hpp"

#include <algorithm>
#include <cmath>
#include <iostream>
#include <limits>
#include <random>
#include <stdexcept>

namespace {
using namespace sweepglass;
constexpr double infinity = std::numeric_limits<double>::infinity();
constexpr double nan_input = std::numeric_limits<double>::quiet_NaN();
constexpr double largest = std::numeric_limits<double>::max();
constexpr double smallest = std::numeric_limits<double>::denorm_min();
const long double tau = 2 * std::acos(-1.L);

void check(bool ok, const char* what) {
    if (!ok) throw std::runtime_error(what);
}

template<class Error = std::invalid_argument, class Fn> void reject(Fn op) {
    try { op(); } catch (const Error&) { return; }
    throw std::runtime_error("invalid noise input accepted");
}

// Direct, unnormalized DFT of the periodic-Hann input. No one-sided scale
// appears in this reference, and the padded samples are exactly zero.
long double dft(const std::vector<double>& input, unsigned fft, unsigned k) {
    long double re = 0, im = 0;
    for (std::size_t i = 0; i < input.size(); ++i) {
        const long double w = (1 - std::cos(tau * i / input.size())) / 2;
        const long double angle = tau * ((i * k) % fft) / fft;
        re += w * input[i] * std::cos(angle);
        im -= w * input[i] * std::sin(angle);
    }
    return re * re + im * im;
}

long double worst = 0;

void compare_dft(unsigned fft, unsigned window) {
    Spectrum spectrum(fft, window);
    NoiseProfile profile(fft, window);
    std::mt19937 gen(1837);
    std::uniform_real_distribution<double> noise(-.6, .6);
    std::vector<unsigned> indices;
    if (fft <= 512) {
        for (unsigned i = 0; i <= fft / 2; ++i) indices.push_back(i);
    } else {
        indices = {0, 1, 3, 67, 911, fft / 4, fft / 2 - 1, fft / 2};
    }
    std::vector<long double> reference(fft / 2 + 1);
    std::vector<double> input(window);
    for (unsigned frame = 0; frame < 5; ++frame) {
        for (unsigned i = 0; i < window; ++i) {
            if (frame == 0) input[i] = .25;
            if (frame == 1) input[i] = i % 2 ? -.625 : .625;
            if (frame == 2) input[i] = noise(gen);
            if (frame == 3) input[i] = .8 * std::cos(2 * std::acos(-1.) * 3.37 * i / window + .31);
            if (frame == 4) input[i] = 0;
        }
        profile.observe(spectrum.analyze(input));
        check(profile.frames() == frame + 1, "profile frame count");
        for (auto k : indices) reference[k] += dft(input, fft, k);
        const auto measured = profile.raw_power();
        check(measured.size() == fft / 2 + 1, "one-sided bin count");
        for (auto k : indices) {
            const auto want = reference[k] / (frame + 1);
            const auto error = std::abs(want - measured[k]) / std::max(1.L, want);
            check(error <= 3e-12L, "direct DFT power mismatch");
            worst = std::max(worst, error);
        }
    }
}

void extremes() {
    // The center of a periodic Hann is 1. A lone impulse there gives
    // constant power at all bins, even with the maximum padding factor.
    for (unsigned window : {16u, 65536u}) {
        NoiseProfile profile(65536, window);
        Spectrum spectrum(65536, window);
        std::vector<double> input(window);
        input[window / 2] = -.5;
        profile.observe(spectrum.analyze(input));
        for (const double value : profile.raw_power()) {
            check(std::abs(value - .25) < 1e-15, "padded impulse");
        }
    }
    NoiseProfile profile(16, 16);
    std::vector<double> amplitudes(9, 1);
    profile.observe(amplitudes);
    const auto loud = profile.raw_power();
    check(loud[0] == 64 && loud[1] == 16 && loud[8] == 64, "endpoint normalization");
    std::fill(amplitudes.begin(), amplitudes.end(), std::ldexp(1., -32));
    for (unsigned i = 0; i < 65536; ++i) profile.observe(amplitudes);
    const auto quiet = profile.raw_power();
    const double expected = (1 + std::ldexp(1., -48)) / 65537;
    check(quiet[0] == expected * 64 && quiet[1] == expected * 16 && quiet[8] == expected * 64,
          "quiet frames lost to rounding");
    check(quiet == profile.raw_power(), "readout changed profile");
}

void validation() {
    for (unsigned fft : {0u, 8u, 24u, 131072u}) reject([&] { NoiseProfile p(fft, 16); });
    for (unsigned window : {0u, 8u, 25u, 128u}) reject([&] { NoiseProfile p(64, window); });
    NoiseProfile profile(32, 16);
    reject<std::logic_error>([&] { profile.raw_power(); });
    std::vector<double> amplitudes(17);
    profile.observe(amplitudes);
    check(profile.raw_power() == amplitudes, "silent profile");
    reject([&] { profile.observe(std::vector<double>(16)); });
    reject([&] { profile.observe(std::vector<double>(18)); });
    amplitudes.front() = .5;
    for (double bad : {-1., infinity, -infinity, nan_input, largest}) {
        amplitudes.back() = bad;
        reject([&] { profile.observe(amplitudes); });
    }
    check(profile.frames() == 1 && profile.raw_power().front() == 0, "partial invalid update");
}

void gain() {
    check(noise_gain(0, 0, 1, .2) == 1 && noise_gain(0, 1, 0, .2) == 1 &&
          noise_gain(1, 0, 100, .2) == 1 && noise_gain(0, 1, .1, .2) == .2, "zero rules");
    check(noise_gain(4, 3, 1, 0) == .5 && noise_gain(4, 3, 1, .6) == .6 &&
          noise_gain(1, 2, 100, 0) == 0 && noise_gain(1, 2, 100, 1) == 1, "power subtraction");
    check(noise_gain(smallest, smallest, .5, 0) == std::sqrt(.5) &&
          noise_gain(largest, largest, .5, 0) == std::sqrt(.5) &&
          noise_gain(smallest, largest, 100, .4) == .4 &&
          noise_gain(largest, smallest, 100, 0) == 1, "extreme gain scaling");
    const double near_one = std::nextafter(1., 0.);
    check(noise_gain(1, near_one, 1, 0) == std::sqrt(1 - near_one), "near cancellation");
    for (double bad : {-1., infinity, -infinity, nan_input}) {
        reject([&] { noise_gain(bad, 0, 0, 0); });
        reject([&] { noise_gain(0, bad, 0, 0); });
        reject([&] { noise_gain(0, 0, bad, 0); });
        reject([&] { noise_gain(0, 0, 0, bad); });
    }
    reject([] { noise_gain(1, 1, std::nextafter(100., infinity), 0); });
    reject([] { noise_gain(1, 1, 1, std::nextafter(1., infinity)); });
    std::mt19937 rng(8491);
    std::uniform_real_distribution<double> unit(0, 1);
    for (unsigned i = 0; i < 10000; ++i) {
        const double power = std::ldexp(1., static_cast<int>(rng() % 2098) - 1074);
        const double noise = power * unit(rng);
        const double factor = i % 2 ? 100 * unit(rng) : unit(rng);
        const double floor = unit(rng);
        const long double ratio = static_cast<long double>(noise) / power;
        const auto expected = std::max<long double>(floor, std::sqrt(std::max(0.L, 1 - factor * ratio)));
        check(std::abs(noise_gain(power, noise, factor, floor) - expected) < 2e-15L,
              "randomized gain mismatch");
    }
}
}  // namespace

int main() {
    validation();
    compare_dft(16, 16);
    compare_dft(32, 16);
    compare_dft(256, 32);
    compare_dft(512, 128);
    compare_dft(65536, 16);
    compare_dft(65536, 65536);
    extremes();
    gain();
    std::cout << "Noise profile tests passed. Max scaled DFT error " << worst << '\n';
}
