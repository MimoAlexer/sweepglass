#include "comparison.hpp"

#include <cmath>
#include <complex>
#include <iostream>
#include <limits>
#include <random>
#include <stdexcept>
#include <vector>

namespace {
using namespace sweepglass;
using Samples = std::vector<double>;
using SpectrumValues = std::vector<std::complex<double>>;
using Complex = std::complex<long double>;
const long double pi = std::acos(-1.0L);

void check(bool ok, const char* message) {
    if (!ok) throw std::runtime_error(message);
}

void near(double actual, long double expected, const char* message, long double tolerance = 2e-12L) {
    check(std::abs(actual - expected) <= tolerance * std::abs(expected), message);
}

void phase(const ComparisonBin& bin, long double degrees) {
    check(bin.phase_deg && std::abs(std::remainder(*bin.phase_deg - degrees, 360.0L)) < 1e-10L,
          "input-minus-reference phase");
}

template<class Error, class Fn> void reject(Fn op) {
    try { op(); } catch (const Error&) { return; }
    throw std::runtime_error("expected comparison error");
}

// Unscaled, direct, periodic Hann DFT. No coherent-amplitude conversion.
Complex dft(const Samples& x, unsigned k, unsigned fft) {
    Complex sum{};
    for (std::size_t i = 0; i < x.size(); ++i) {
        const auto w = (1.0L - std::cos(2 * pi * i / x.size())) / 2;
        const auto t = -2 * pi * i * k / fft;
        sum += x[i] * w * Complex(std::cos(t), std::sin(t));
    }
    return sum;
}

void direct(unsigned fft, unsigned window, unsigned first, unsigned last) {
    constexpr unsigned rate = 44100, frames = 5;
    Comparison compare(fft, rate, first, last, window);
    Spectrum spectrum(fft, window);
    SpectrumValues coeff;
    struct Oracle { long double x{}, r{}, d{}; Complex cross{}; };
    std::vector<Oracle> totals(fft / 2 + 1);
    std::mt19937 gen(10283);
    for (unsigned f = 0; f < frames; ++f) {
        Samples x(window), r(window), d(window);
        for (unsigned i = 0; i < window; ++i) {
            x[i] = (static_cast<double>(gen() % 2049) - 1024) / 1024;
            r[i] = (static_cast<double>(gen() % 2049) - 1024) / 1024;
            d[i] = x[i] - r[i];
        }
        spectrum.analyze(x, &coeff);
        compare.observe(coeff, x, r);
        check(compare.frames() == f + 1, "frame count");
        for (unsigned k = first; k <= last; ++k) {
            const auto a = dft(x, k, fft), b = dft(r, k, fft);
            auto& t = totals[k];
            t.x += std::norm(a);
            t.r += std::norm(b);
            t.d += std::norm(dft(d, k, fft));
            t.cross += std::conj(b) * a;
        }
    }
    for (unsigned k = first; k <= last; ++k) {
        const auto b = compare.at(k);
        const auto& t = totals[k];
        const auto scale = (k && k != fft / 2 ? 2 : 1) / (rate * (3.0L * window / 8) * frames);
        near(b.reference_psd, scale * t.r, "reference density");
        near(b.input_psd, scale * t.x, "input density");
        near(b.difference_psd, scale * t.d, "residual density");
        near(b.coherence.value(), std::norm(t.cross) / (t.x * t.r), "squared coherence");
        check(std::abs(b.change_db.value() - 10.0L * std::log10(t.x / t.r)) < 2e-12L, "power ratio");
        phase(b, std::arg(t.cross) * 180 / pi);
    }
}

void tones() {
    constexpr unsigned m = 64, n = 256, k = 28;
    Spectrum spectrum(n, m);
    SpectrumValues coeff;
    for (double degrees : {-90., 0., 30., 180.}) {
        Comparison compare(n, 48000, k, k, m);
        Samples r(m), x(m);
        for (unsigned i = 0; i < m; ++i) {
            const auto angle = 2 * pi * k * i / n;
            r[i] = static_cast<double>(std::cos(angle) / 4);
            x[i] = static_cast<double>(std::cos(angle + degrees * pi / 180) / 2);
        }
        spectrum.coefficients(x, coeff);
        for (unsigned f = 0; f < 2; ++f) {
            compare.observe(coeff, x, r);
            const auto b = compare.at(k);
            phase(b, degrees);
            near(b.change_db.value(), 20 * std::log10(2.0L), "gain in dB");
            near(b.difference_psd / b.reference_psd, 5 - 4 * std::cos(degrees * pi / 180),
                 "phase-sensitive null");
            if (!f) check(!b.coherence, "one frame has no coherence");
            else near(b.coherence.value(), 1, "coherent tone");
        }
    }
}

void cancellation() {
    constexpr unsigned m = 64, rate = 48000;
    Spectrum spectrum(m);
    SpectrumValues coeff;
    const Samples one(m, 1), negative(m, -1), zero(m, 0);
    Comparison compare(m, rate, 0, m / 2, 0);
    spectrum.coefficients(negative, coeff);
    compare.observe(coeff, negative, one);
    auto b = compare.at(0);
    check(b.phase_deg == 180 && b.change_db == 0 && !b.coherence, "polarity inversion");
    near(b.difference_psd, 4.0L * b.input_psd, "full negative residual");
    spectrum.coefficients(one, coeff);
    compare.observe(coeff, one, one);
    b = compare.at(0);
    check(!b.phase_deg && b.coherence == 0 && b.change_db == 0, "zero cross power is resolved");
    near(b.difference_psd, 2.0L * b.input_psd, "averaged null");

    Comparison identity(m, rate, 0, m / 2, m);
    Samples x(m);
    for (unsigned i = 0; i < m; ++i) x[i] = (i % 2 ? .75 : -.875);
    spectrum.coefficients(x, coeff);
    identity.observe(coeff, x, x);
    identity.observe(coeff, x, x);
    for (unsigned k = 0; k <= m / 2; ++k) {
        const auto equal = identity.at(k);
        check(equal.difference_psd == 0 && equal.input_psd == equal.reference_psd, "identity residual");
    }
    check(identity.at(m / 2).change_db == 0 && identity.at(m / 2).phase_deg == 0, "identity phase");

    // One ULP on a large common signal. A PSD formed by subtracting
    // auto- and cross-power would lose this residual to cancellation.
    Comparison tiny(m, rate, 0, m / 2, m);
    Samples altered = x;
    altered[m / 2] = std::nextafter(x[m / 2], 1.);
    const long double delta = altered[m / 2] - x[m / 2];
    tiny.observe(coeff, x, altered);
    for (unsigned k = 0; k <= m / 2; ++k) {
        const int sides = k && k != m / 2 ? 2 : 1;
        near(tiny.at(k).difference_psd, sides * delta * delta / (rate * (3.0L * m / 8)), "one-ULP null");
    }

    for (bool silent_input : {false, true}) {
        Comparison silent(m, rate, 0, 0, m);
        const auto& input = silent_input ? zero : one;
        const auto& reference = silent_input ? one : zero;
        spectrum.coefficients(input, coeff);
        silent.observe(coeff, input, reference);
        silent.observe(coeff, input, reference);
        b = silent.at(0);
        check(!b.phase_deg && !b.coherence && !b.change_db, "silence must suppress ratios");
        near(b.difference_psd, 2.0L * m / (3 * rate), "single-channel silence");
    }
}

void resolution() {
    constexpr unsigned n = 64;
    Spectrum spectrum(n);
    SpectrumValues coeff;
    Samples r(n), x(n);
    for (unsigned i = 0; i < n; ++i) {
        x[i] = i % 2 ? .5 : -.5;
        r[i] = .75 + x[i] * 0x1p-49;
    }
    spectrum.coefficients(x, coeff);
    Comparison crop(n, n, n / 2, n / 2, n);
    crop.observe(coeff, x, r);
    crop.observe(coeff, x, r);
    const auto small = crop.at(n / 2);
    check(small.input_psd > 0 && small.reference_psd > 0 && !small.coherence
          && !small.phase_deg && !small.change_db, "crop must respect strong out-of-band DC");

    // Individual densities are finite and positive, but their ratio overflows.
    Comparison extreme(n, n, 0, 0, n);
    x.assign(n, 1.);
    r.assign(n, 1e-155);
    spectrum.coefficients(x, coeff);
    extreme.observe(coeff, x, r);
    const auto loud = extreme.at(0);
    near(loud.change_db.value(), 3100, "logarithmic gain across extreme levels");
}

void validation() {
    reject<std::invalid_argument>([] { Comparison invalid(32, 0, 0, 16, 16); });
    reject<std::invalid_argument>([] { Comparison invalid(32, 8000, 0, 17, 16); });
    reject<std::invalid_argument>([] { Comparison invalid(32, 8000, 0, 16, 64); });
    Comparison compare(32, 8000, 0, 3, 16);
    reject<std::logic_error>([&] { compare.at(0); });
    reject<std::out_of_range>([&] { compare.at(4); });
    Samples x(16, .75);
    SpectrumValues coeff;
    Spectrum(32, 16).coefficients(x, coeff);
    compare.observe(coeff, x, x);
    const auto before = compare.at(0);
    reject<std::invalid_argument>([&] { compare.observe({}, x, x); });
    reject<std::invalid_argument>([&] { compare.observe(coeff, {}, x); });
    reject<std::invalid_argument>([&] { compare.observe(coeff, x, {}); });
    auto bad = x;
    bad.front() = std::numeric_limits<double>::quiet_NaN();
    reject<std::invalid_argument>([&] { compare.observe(coeff, bad, x); });
    bad.front() = 1.125;
    reject<std::invalid_argument>([&] { compare.observe(coeff, x, bad); });
    coeff.back() = {0., std::numeric_limits<double>::infinity()};
    reject<std::invalid_argument>([&] { compare.observe(coeff, x, Samples(16, 0)); });
    check(compare.frames() == 1 && compare.at(0).input_psd == before.input_psd
          && compare.at(0).difference_psd == 0, "invalid frame changed statistics");
}
}  // namespace

int main() {
    direct(16, 16, 0, 8);
    direct(128, 32, 0, 64);
    direct(128, 64, 11, 19);
    direct(65536, 16, 32767, 32768);
    tones();
    cancellation();
    resolution();
    validation();
    std::cout << "two-file spectral comparison tests passed\n";
}
