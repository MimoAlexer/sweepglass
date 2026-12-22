#include "harmonics.hpp"

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <iostream>
#include <limits>
#include <numeric>
#include <stdexcept>
#include <vector>

namespace {
using sweepglass::HarmonicFit;
using sweepglass::HarmonicMeter;
using Column = std::vector<long double>;
const long double turn = 2 * std::acos(-1.0L);

void check(bool ok, const char* what) {
    if (!ok) throw std::runtime_error(what);
}

template<class Fn> void invalid(Fn fn) {
    try { fn(); } catch (const std::invalid_argument&) { return; }
    throw std::runtime_error("invalid input accepted");
}

long double dot(const Column& a, const Column& b) {
    return std::inner_product(a.begin(), a.end(), b.begin(), 0.0L);
}

// Independent uncentered, full-length modified Gram-Schmidt QR. Project
// the residual on Q directly, then solve R for the original coefficients.
HarmonicFit reference(const std::vector<double>& samples, unsigned rate, double hz, unsigned count) {
    const unsigned width = count * 2 + 1;
    const auto n = samples.size();
    std::vector<Column> q(width, Column(n, 1)), r(width, Column(width));
    Column rhs(width), residual(samples.begin(), samples.end());
    for (unsigned h = 1; h <= count; ++h) {
        for (std::size_t i = 0; i < n; ++i) {
            const long double angle = turn * h * i * hz / rate;
            q[2 * h - 1][i] = std::cos(angle);
            q[2 * h][i] = std::sin(angle);
        }
    }
    for (unsigned j = 0; j < width; ++j) {
        for (unsigned k = 0; k < j; ++k) {
            r[k][j] = dot(q[k], q[j]);
            for (std::size_t i = 0; i < n; ++i) q[j][i] -= r[k][j] * q[k][i];
        }
        r[j][j] = std::sqrt(dot(q[j], q[j]));
        for (auto& x : q[j]) x /= r[j][j];
        rhs[j] = dot(q[j], residual);
        for (std::size_t i = 0; i < n; ++i) residual[i] -= rhs[j] * q[j][i];
    }
    for (unsigned j = width; j-- > 0;) {
        for (unsigned k = j + 1; k < width; ++k) rhs[j] -= r[j][k] * rhs[k];
        rhs[j] /= r[j][j];
    }
    HarmonicFit fit{};
    fit.dc = static_cast<double>(rhs[0]);
    fit.residual_rms = static_cast<double>(std::sqrt(dot(residual, residual) / n));
    for (unsigned h = 1; h <= count; ++h) {
        fit.amplitudes[h - 1] = static_cast<double>(std::hypot(rhs[2 * h - 1], rhs[2 * h]));
    }
    return fit;
}

void compare_qr() {
    struct Case { unsigned n, rate, count; };
    double worst_level = 0, worst_relative = 0;
    for (const Case c : {Case{16, 44100, 3}, Case{32, 1, 7}, Case{64, 48000, 15},
                         Case{128, 48000, 2}, Case{256, 44100, 5},
                         Case{512, std::numeric_limits<unsigned>::max(), 16}}) {
        const double low = 2.0 * c.rate / c.n;
        const double high = (c.rate / 2.0 - static_cast<double>(c.rate) / c.n) / c.count;
        for (const double hz : {low, std::nextafter(low, high), low + (high - low) * .373,
                                std::nextafter(high, low)}) {
            const HarmonicMeter meter(c.n, c.rate, hz, c.count);
            std::vector<double> data(c.n);
            for (int bits : {24, 32}) {
                const long double scale = std::ldexp(1.0L, bits - 1);
                for (unsigned i = 0; i < c.n; ++i) {
                    long double x = .21L;
                    for (unsigned h = 1; h <= c.count; ++h) {
                        const long double phase = turn * i * h * hz / c.rate + .173L * bits * h;
                        x += (h == 1 ? .41L : .02L / h) * std::cos(phase);
                    }
                    data[i] = static_cast<double>(std::round(x * scale) / scale);
                }
                const auto got = meter.measure(data);
                const auto want = reference(data, c.rate, hz, c.count);
                double delta = std::abs(got.dc - want.dc);
                for (unsigned j = 0; j < 16; ++j) {
                    check(std::isfinite(got.amplitudes[j]), "invalid amplitude");
                    delta = std::max(delta, std::abs(got.amplitudes[j] - want.amplitudes[j]));
                    if (j >= c.count) check(got.amplitudes[j] == 0, "unused order");
                }
                check(delta < 5e-14, "QR amplitude or DC mismatch");
                const double rms_delta = std::abs(got.residual_rms - want.residual_rms);
                check(rms_delta < 5e-14, "QR residual mismatch");
                // Integer-cycle, few-sample patterns can quantize into the
                // fitted span, making a relative residual test meaningless.
                if (want.residual_rms > 1e-11) {
                    worst_relative = std::max(worst_relative, rms_delta / want.residual_rms);
                }
                worst_level = std::max(worst_level, delta);
            }
        }
    }
    check(worst_relative < 3e-5, "lost PCM quantization residual");
    std::cout << "Harmonic QR max level error " << worst_level
              << ", max relative residual error " << worst_relative << '\n';
}

void long_frames() {
    constexpr unsigned n = 65536, rate = 64 * n, count = 16;
    constexpr unsigned high = (n / 2 - 1) * 4;
    std::vector<double> samples(n);
    double worst = 0;
    for (unsigned hz : {133u, high - 3, high}) {
        const HarmonicMeter meter(n, rate, hz, count);
        const auto level = [](unsigned h) {
            if (h == 1) return .47L;
            if (h == 2) return std::ldexp(1.0L, -30);
            return .033L / h;
        };
        for (unsigned i = 0; i < n; ++i) {
            long double x = -.125L;
            for (unsigned h = 1; h <= count; ++h) {
                const auto cycles = (std::uint64_t{i} * hz * h) % rate;
                x += level(h) * std::cos(turn * cycles / rate + .714L * h);
            }
            samples[i] = static_cast<double>(x);
        }
        const auto got = meter.measure(samples);
        check(std::abs(got.dc + .125) < 5e-14, "long-frame DC");
        check(got.residual_rms < 5e-14, "exact harmonic mixture left a residual");
        worst = std::max(worst, got.residual_rms);
        for (unsigned h = 1; h <= count; ++h) {
            check(std::abs(got.amplitudes[h - 1] - level(h)) < 5e-14, "known harmonic level");
        }
    }
    std::cout << "Harmonic long-frame max pure residual " << worst << '\n';

    // One PCM32 count on near-full DC. On a Fourier grid each harmonic
    // removes exactly 2/N of the impulse energy, and DC removes 1/N.
    const double lsb = std::ldexp(1.0, -31), base = 1 - 3 * lsb;
    const HarmonicMeter meter(n, n, 2, count);
    std::fill(samples.begin(), samples.end(), base);
    for (unsigned i : {0u, n / 2, n - 1}) {
        samples[i] += lsb;
        const auto fit = meter.measure(samples);
        check(fit.dc == base + lsb / n, "one-count DC");
        for (auto a : fit.amplitudes) check(std::abs(a - 2 * lsb / n) < 2e-23, "one-count level");
        const double expected = lsb * std::sqrt((1 - (1.0 + 2 * count) / n) / n);
        check(std::abs(fit.residual_rms - expected) < 2e-23, "one-count residual");
        samples[i] = base;
    }
}

void validation() {
    constexpr double low = 1500, high = 5812.5;
    const double infinity = std::numeric_limits<double>::infinity();
    const double nan = std::numeric_limits<double>::quiet_NaN();
    for (unsigned n : {0u, 8u, 95u, 131072u}) invalid([&] { HarmonicMeter(n, 48000, 1500, 4); });
    for (unsigned count : {0u, 1u, 17u}) invalid([&] { HarmonicMeter(256, 48000, 500, count); });
    invalid([] { HarmonicMeter(64, 0, 0, 4); });
    invalid([] { HarmonicMeter(16, 48000, 6000, 4); });
    for (double hz : {0.0, -1.0, std::nextafter(low, 0.0), std::nextafter(high, infinity),
                      infinity, -infinity, nan}) {
        invalid([&] { HarmonicMeter(64, 48000, hz, 4); });
    }
    for (double hz : {low, high}) {
        const HarmonicMeter meter(64, 48000, hz, 4);
        for (unsigned n : {0u, 63u, 65u}) invalid([&] { meter.measure(std::vector<double>(n)); });
        std::vector<double> samples(64);
        for (unsigned i : {0u, 31u, 32u, 63u}) {
            for (double x : {nan, infinity, -infinity}) {
                samples[i] = x;
                invalid([&] { meter.measure(samples); });
            }
            samples[i] = 0;
        }
        for (double value : {0.0, .3, -1.0}) {
            std::fill(samples.begin(), samples.end(), value);
            const auto fit = meter.measure(samples);
            check(fit.dc == value && fit.residual_rms == 0, "constant signal");
            for (double x : fit.amplitudes) check(x == 0, "spurious harmonic on DC");
        }
    }
}
}  // namespace

int main() {
    validation();
    compare_qr();
    long_frames();
    std::cout << "Harmonic meter tests passed\n";
}
