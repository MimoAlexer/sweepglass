#include "pitch.hpp"

#include <algorithm>
#include <cmath>
#include <iostream>
#include <limits>
#include <numeric>
#include <random>
#include <stdexcept>
#include <vector>

namespace {

using sweepglass::PitchDetector;
const double tau = 2.0 * std::acos(-1.0);

void check(bool pass, const char* message) {
    if (!pass) throw std::runtime_error(message);
}

std::vector<double> tone(std::size_t n, double period, double phase,
                         double gain = 0.625, double dc = 0.0) {
    std::vector<double> frame(n);
    for (std::size_t i = 0; i < n; ++i) {
        frame[i] = dc + gain * std::sin(tau * static_cast<double>(i) / period + phase);
    }
    return frame;
}

// Independent time-domain normalized square difference. No FFT, prefix
// sums or correlation identity. Compute the squared distance at each lag.
std::vector<long double> direct_nsdf(const std::vector<double>& x) {
    const auto n = x.size();
    const long double mean = std::accumulate(x.begin(), x.end(), 0.0L) / n;
    std::vector<long double> result(n / 2 + 2);
    for (std::size_t k = 0; k < result.size(); ++k) {
        long double diff = 0, energy = 0;
        for (std::size_t i = k; i < n; ++i) {
            const long double a = x[i] - mean;
            const long double b = x[i - k] - mean;
            diff += (a - b) * (a - b);
            energy += a * a + b * b;
        }
        result[k] = energy > 0 ? 1 - diff / energy : 0;
    }
    return result;
}

void check_reference() {
    PitchDetector detector(256, 8192, 64, 2048, 0.8);
    std::mt19937 rng(827);
    std::uniform_real_distribution<double> noise(-0.04, 0.04);
    double worst = 0;
    for (double period : {4.5, 7.31, 9.625, 19.28, 52.11, 101.1}) {
        for (double phase : {0.0, 0.35, 1.62}) {
            auto x = tone(256, period, phase, 0.55, 0.3);
            for (auto& value : x) value += noise(rng);
            const auto z = direct_nsdf(x);
            auto k = static_cast<std::size_t>(std::round(period));
            if (z[k - 1] > z[k]) --k;
            if (z[k + 1] > z[k]) ++k;
            // Reconstruct the fitted phase by the tangent half-angle identity.
            const long double angle = std::acos(z[1]);
            const long double curvature = 2 * z[k] - z[k - 1] - z[k + 1];
            const long double ratio = (z[k + 1] - z[k - 1]) / curvature;
            const long double shift = std::atan(ratio * std::tan(angle / 2));
            const long double height = z[k] + (1 / std::cos(shift) - 1) *
                                       curvature / (2 * (1 - z[1]));
            const double expected_hz = static_cast<double>(8192 / (k + shift / angle));
            const double expected_clarity = std::min(1.0, static_cast<double>(height));
            const auto fit = detector.analyze(x);
            check(fit && std::abs(fit->hz - expected_hz) < 1e-8, "direct NSDF frequency");
            worst = std::max(worst, std::abs(fit->clarity - expected_clarity));
            check(fit->clarity >= 0.8 && fit->clarity <= 1, "invalid clarity");
        }
    }
    check(worst < 1e-11, "direct NSDF clarity");
    std::cout << "Direct NSDF: 18 noisy frames, max clarity error " << worst << '\n';
}

void check_tones() {
    for (std::size_t n = 16; n <= 65536; n *= 2) {
        const double half = static_cast<double>(n) / 2.0;
        PitchDetector detector(n, 65536, 65536 / half, 16384, 1.0);
        for (const double period : {4.0, half}) {
            const auto fit = detector.analyze(tone(n, period, 0.73, 0.35, -0.53));
            check(fit && fit->hz == 65536 / period && fit->clarity == 1.0,
                  "exact period at supported limit");
        }
    }
    PitchDetector detector(2048, 48000, 60, 12000, 0.8);
    for (double hz : {82.407, 110.0, 220.0, 440.0, 997.25, 1321.63, 3901.4, 10666.67}) {
        for (double phase : {0.0, 0.59, 1.37}) {
            auto x = tone(2048, 48000 / hz, phase);
            for (auto& v : x) v = std::round(v * 32768) / 32768;
            const auto fit = detector.analyze(x);
            check(fit && std::abs(fit->hz / hz - 1) < 0.0002, "PCM16 tone pitch");
        }
    }
    for (double ratio : {2.0, 4.0, 6.0}) {
        for (double hz : {82.407, 220.0, 440.0, 997.25, 1321.63}) {
            auto frame = tone(2048, 48000 / hz, 0.2, 0.8 / (1 + ratio));
            const auto second = tone(2048, 24000 / hz, 0.83, 0.8 * ratio / (1 + ratio));
            for (std::size_t i = 0; i < frame.size(); ++i) frame[i] += second[i];
            const auto fit = detector.analyze(frame);
            check(fit && std::abs(fit->hz / hz - 1) < 0.0005, "second harmonic dominated");
        }
    }
}

void check_rejection() {
    PitchDetector detector(2048, 48000, 100, 500, 0.8);
    check(!detector.analyze(std::vector<double>(2048)), "silence");
    check(!detector.analyze(std::vector<double>(2048, 0.75)), "constant offset");
    check(!detector.analyze(tone(2048, 120, 0, 1.2e-5, 0.75)), "AC RMS below floor");
    check(detector.analyze(tone(2048, 120, 0, 1.6e-5, 0.75)).has_value(), "quiet AC tone");
    for (double hz : {80.0, 600.0, 750.0, 1000.0, 1800.0, 13000.0, 20000.0}) {
        check(!detector.analyze(tone(2048, 48000 / hz, 0.34)), "out-of-band alias");
    }
    PitchDetector wide(512, 16000, 62.5, 4000, 0.8);
    std::mt19937 rng(924);
    std::uniform_real_distribution<double> uniform(-0.95, 0.95);
    std::vector<double> noise(512);
    for (int i = 0; i < 64; ++i) {
        for (auto& x : noise) x = uniform(rng);
        check(!wide.analyze(noise), "seeded noise accepted");
    }
    check(wide.analyze(tone(512, 40, 0)).has_value(), "state after rejected frames");
}

template<class F>
void rejects(F action) {
    try {
        action();
    } catch (const std::invalid_argument&) {
        return;
    }
    throw std::runtime_error("invalid argument accepted");
}

void check_validation() {
    const double nan = std::numeric_limits<double>::quiet_NaN();
    rejects([] { PitchDetector invalid(19, 8000, 1000, 2000, 0.9); });
    rejects([] { PitchDetector invalid(32, 0, 500, 2000, 0.8); });
    rejects([] { PitchDetector invalid(32, 8000, 499, 2000, 0.8); });
    rejects([] { PitchDetector invalid(32, 8000, 500, 2001, 0.8); });
    rejects([] { PitchDetector invalid(32, 8000, 500, 500, 0.8); });
    for (double threshold : {-0.01, 1.01, nan}) {
        rejects([&] { PitchDetector invalid(32, 8000, 500, 2000, threshold); });
    }
    rejects([&] { PitchDetector invalid(32, 8000, nan, 2000, 0.8); });
    PitchDetector detector(32, 8000, 500, 2000, 0);
    rejects([&] { detector.analyze(std::vector<double>(31)); });
    rejects([&] { detector.analyze(std::vector<double>(32, nan)); });
}

}  // namespace

int main() {
    try {
        check_reference();
        check_tones();
        check_rejection();
        check_validation();
        std::cout << "Pitch tests passed\n";
    } catch (const std::exception& error) {
        std::cerr << "Pitch test failed: " << error.what() << '\n';
        return 1;
    }
}
