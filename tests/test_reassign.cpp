#include "reassign.hpp"
#include "spectrum.hpp"

#include <algorithm>
#include <cmath>
#include <complex>
#include <iostream>
#include <limits>
#include <random>
#include <stdexcept>

namespace {
using namespace sweepglass;
using Samples = std::vector<double>;
using Coefficients = std::vector<std::complex<double>>;
using Wide = std::complex<long double>;
constexpr unsigned rate = 48000;
const long double pi = std::acos(-1.L);
double worst_impulse = 0, worst_carrier = 0;
long double worst_time = 0, worst_hz = 0;

void check(bool ok, const char* what) {
    if (!ok) throw std::runtime_error(what);
}

template<class Fn> void reject(Fn op) {
    try { op(); } catch (const std::invalid_argument&) { return; }
    throw std::runtime_error("invalid reassignment input accepted");
}

// Direct real-window DFTs in natural order. Neither packed transforms nor
// the one-sided coefficient normalization enter this oracle.
void direct(const Samples& input, unsigned fft) {
    const auto m = static_cast<unsigned>(input.size());
    Spectrum spectrum(fft, m);
    Reassignment plan(fft, m, rate);
    Coefficients coefficients;
    spectrum.analyze(input, &coefficients);
    const auto& got = plan.estimate(input, coefficients);
    check(got.size() == fft / 2 + 1, "wrong grid size");
    for (unsigned k = 0; k <= fft / 2; ++k) {
        Wide x{}, xt{}, xd{};
        for (unsigned n = 0; n < m; ++n) {
            const auto z = static_cast<long double>(input[n]) * std::polar(1.L, -2 * pi * (n * k % fft) / fft);
            const auto s = std::sin(pi * n / m);
            const auto w = s * s;
            x += w * z;
            xt += (n - m / 2.L) * w * z;
            xd += (pi / m) * std::sin(2 * pi * n / m) * z;
        }
        check(got[k].valid == (coefficients[k] != std::complex<double>{}), "unexpected validity");
        if (std::abs(x) < .005L) continue;  // Avoid nulls of the synthetic tones.
        const auto time = m / 2.L + (xt / x).real();
        const auto hz = rate * (static_cast<long double>(k) / fft - (xd / x).imag() / (2 * pi));
        const auto dt = std::abs(time - got[k].sample_offset);
        const auto df = std::abs(hz - got[k].frequency_hz);
        worst_time = std::max(worst_time, dt);
        worst_hz = std::max(worst_hz, df);
        check(dt < 2e-9L && df < 2e-7L, "direct DFT mismatch");
    }
}

void oracle() {
    std::mt19937 gen(217);
    std::uniform_real_distribution<double> noise(-.8, .8);
    for (unsigned m : {16u, 32u, 128u}) {
        Samples input(m);
        for (auto& x : input) x = noise(gen);
        direct(input, m);
        direct(input, 4 * m);
        for (unsigned i = 0; i < m; ++i) {
            const auto phase = 2 * pi * 3.37L * i / m + .79L;
            input[i] = static_cast<double>(.5L * std::cos(phase));
        }
        direct(input, 2 * m);
    }
}

void impulses(unsigned fft, unsigned m) {
    Spectrum spectrum(fft, m);
    Reassignment plan(fft, m, rate);
    Coefficients coefficients;
    Samples frame(m);
    const Reassigned* address = nullptr;
    for (unsigned position : {1u, m / 4, m / 2, m - 1, 0u}) {
        frame[position] = -.5;
        spectrum.analyze(frame, &coefficients);
        const auto& got = plan.estimate(frame, coefficients);
        if (address) check(address == got.data(), "result allocation changed");
        address = got.data();
        for (unsigned k = 0; k <= fft / 2; ++k) {
            if (!position) {
                check(!got[k].valid, "zero Hann weight should erase first sample");
                continue;
            }
            check(got[k].valid, "impulse bin unexpectedly blank");
            const auto dt = std::abs(got[k].sample_offset - position);
            const auto df = std::abs(got[k].frequency_hz - static_cast<double>(k) * rate / fft);
            worst_impulse = std::max(worst_impulse, dt);
            worst_carrier = std::max(worst_carrier, df);
            check(dt < 2e-6 && df < 2e-8, "impulse position or frequency");
        }
        frame[position] = 0;
    }
}

void tones() {
    constexpr unsigned m = 256, bin = 27;
    for (unsigned fft : {m, 4 * m}) {
        Spectrum spectrum(fft, m);
        Reassignment plan(fft, m, rate);
        Coefficients coefficients;
        Samples frame(m);
        for (double phase : {0., .7, 2.3}) {
            for (unsigned i = 0; i < m; ++i) {
                frame[i] = static_cast<double>(.7L * std::cos(2 * pi * bin * i / m + phase));
            }
            spectrum.analyze(frame, &coefficients);
            const auto& row = plan.estimate(frame, coefficients);
            // The two first Hann neighbors should move in opposite directions.
            for (unsigned j : {bin - 1, bin, bin + 1}) {
                const auto& peak = row[j * (fft / m)];
                check(peak.valid && std::abs(peak.frequency_hz - static_cast<double>(rate) * bin / m) < 2e-10,
                      "stationary tone frequency");
                if (phase == 0) check(std::abs(peak.sample_offset - m / 2) < 1e-11, "symmetric tone");
            }
        }
    }
}

void limits() {
    Reassignment plan(16, 16, rate);
    Spectrum spectrum(16);
    Coefficients coefficients;
    Samples x(16);
    x[4] = -1;
    x[8] = .55;
    spectrum.analyze(x, &coefficients);
    const auto& wide = plan.estimate(x, coefficients);
    check(wide[0].valid && std::abs(wide[0].sample_offset - 48) < 1e-11, "unclipped time");
    check(wide[0].frequency_hz == 0 && wide[8].frequency_hz == rate / 2, "endpoint frequencies");
    coefficients[0] = {std::numeric_limits<double>::denorm_min(), 0};
    check(!plan.estimate(x, coefficients)[0].valid, "non-finite result");

    x.assign(16, 0);
    x[4] = 1e-220;
    spectrum.analyze(x, &coefficients);
    const auto& tiny = plan.estimate(x, coefficients);
    for (const auto& value : tiny) {
        check(value.valid && std::abs(value.sample_offset - 4) < 1e-12, "tiny nonzero bin");
    }
    x.assign(16, .5);
    spectrum.analyze(x, &coefficients);
    const auto& dc = plan.estimate(x, coefficients);
    check(dc[0].valid && dc[1].valid && std::abs(dc[1].frequency_hz) < 1e-10, "DC neighbor");
    for (unsigned i = 2; i <= 8; ++i) check(!dc[i].valid, "zero coefficient");
}

void validation() {
    for (unsigned n : {0u, 8u, 31u, 131072u}) {
        reject([&] { Reassignment bad(n, 16, rate); });
        reject([&] { Reassignment bad(64, n, rate); });
    }
    reject([] { Reassignment bad(16, 32, rate); });
    reject([] { Reassignment bad(16, 16, 0); });
    Reassignment plan(32, 16, rate);
    Samples frame(16, .25);
    Spectrum spectrum(32, 16);
    Coefficients coefficients;
    spectrum.analyze(frame, &coefficients);
    const auto& row = plan.estimate(frame, coefficients);
    const auto previous = row;
    for (unsigned n : {15u, 17u, 32u}) reject([&] { plan.estimate(Samples(n), coefficients); });
    for (unsigned n : {16u, 18u, 32u}) reject([&] { plan.estimate(frame, Coefficients(n)); });
    const auto inf = std::numeric_limits<double>::infinity();
    for (double bad : {inf, -inf, std::numeric_limits<double>::quiet_NaN()}) {
        auto samples = frame;
        samples.back() = bad;
        reject([&] { plan.estimate(samples, coefficients); });
        auto copy = coefficients;
        copy.back() = {bad, 0};
        reject([&] { plan.estimate(frame, copy); });
        copy.back() = {0, bad};
        reject([&] { plan.estimate(frame, copy); });
    }
    for (unsigned i = 0; i < row.size(); ++i) {
        check(previous[i].valid == row[i].valid && previous[i].sample_offset == row[i].sample_offset &&
              previous[i].frequency_hz == row[i].frequency_hz, "invalid call changed results");
    }
}
}  // namespace

int main() {
    validation();
    limits();
    oracle();
    tones();
    impulses(16, 16);
    impulses(512, 128);
    impulses(65536, 16);
    impulses(65536, 65536);
    std::cout << "Reassignment direct DFT max errors " << worst_time << " samples, "
              << worst_hz << " Hz. Impulses " << worst_impulse << " samples, "
              << worst_carrier << " Hz\n";
}
