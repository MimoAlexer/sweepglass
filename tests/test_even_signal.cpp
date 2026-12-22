#include "bands.hpp"
#include "coherence.hpp"
#include "delay.hpp"
#include "features.hpp"
#include "flux.hpp"
#include "pitch.hpp"
#include "psd.hpp"
#include "spectrum.hpp"

#include <algorithm>
#include <array>
#include <cmath>
#include <complex>
#include <iostream>
#include <numeric>
#include <stdexcept>
#include <vector>

namespace {
using namespace sweepglass;
using Samples = std::vector<double>;
using SpectrumData = std::vector<std::complex<double>>;
constexpr unsigned rate = 48000;
const auto turn = 2 * std::acos(-1.0L);

void check(bool ok, const char* what) {
    if (!ok) throw std::runtime_error(what);
}

void near(double value, long double expected, const char* what) {
    if (!(std::abs(value - expected) <= 2e-12L * std::max(1e-16L, std::abs(expected)))) {
        std::cerr << what << " expected " << expected << ", got " << value << '\n';
        throw std::runtime_error(what);
    }
}

// A center impulse deposits equal power in all N two-sided bins. Delaying
// the other channel by one sample gives a known complex phase and Hann gain.
// Varying the two levels independently gives non-unit coherence.
void impulses(unsigned m, unsigned n) {
    const unsigned half = n / 2;
    const long double energy = 3.0L * m / 8;  // Sum of squared periodic Hann weights.
    const auto next_weight = (1 + std::cos(turn / m)) / 2;
    const long double hz = static_cast<long double>(rate) / n;
    Spectrum spectrum(n, m);
    Welch psd(n, rate, 0, half, m);
    Coherence coherence(n, rate, 0, half, m);
    OctaveBands bands(n, rate, 0, half, m, 3);
    FluxMeter flux(n, m, 0, half);
    constexpr std::array<double, 5> left{0, .25, .5, .25, 0};
    constexpr std::array<double, 5> right{0, .5, .25, -.25, 0};
    Samples x(m), y(m);
    SpectrumData a, b;
    long double xx = 0, yy = 0, xy = 0;
    for (unsigned t = 0; t < left.size(); ++t) {
        x[m / 2] = left[t];
        y[m / 2 + 1] = right[t];
        xx += left[t] * left[t];
        yy += right[t] * right[t] * next_weight * next_weight;
        xy += left[t] * right[t] * next_weight;
        const auto& amplitude = spectrum.analyze(x, &a);
        spectrum.coefficients(y, b);
        psd.update(amplitude);
        coherence.update(a, b);
        bands.update(amplitude);
        const auto change = flux.update(amplitude);
        check(change.has_value() == (t > 0), "first flux frame");
        if (change) {
            const auto step = (left[t] - left[t - 1]) / std::sqrt(energy);
            near(change->rise, std::max(step, 0.0L), "rise amplitude");
            near(change->fall, std::max(-step, 0.0L), "fall amplitude");
        }
        const auto valid = m / 2 + 2;
        const auto row = features(x, valid, amplitude, rate, 0, half);
        near(row.rms, left[t] / std::sqrt(static_cast<long double>(valid)), "valid sample RMS");
        near(row.peak, left[t], "valid peak");
        const auto power = left[t] * left[t] / energy;
        near(row.band_power, power, "full power");
        near(band_power(amplitude, 1, half - 1, m), power * (n - 2) / n, "cropped power");
        if (power) {
            near(row.centroid_hz.value(), rate / 4.0L, "centroid");
            near(row.rolloff_hz.value(), std::ceil((.85L * n - 1) / 2) * hz, "rolloff");
            near(row.flatness.value(), std::exp2((half - 1.0L) / (half + 1)) * (half + 1) / n,
                 "one-sided flatness");
        }
    }
    const auto mean = xx / (left.size() * energy);
    Samples summary(half + 1);
    for (unsigned k = 0; k <= half; ++k) {
        const auto copies = (k == 0 || k == half) ? 1 : 2;
        const auto density = copies * mean / rate;
        const auto p = psd.at(k);
        near(p.mean_power, density * hz, "Welch power");
        near(p.psd_per_hz, density, "Welch density");
        check(p.max_frame == 2, "Welch maximum");
        summary[k] = psd.rms_amplitude(k);
        near(summary[k], 2 * copies * std::sqrt(xx / left.size()) / m, "RMS amplitude");
        const auto c = coherence.at(k);
        near(c.left_psd, density, "left PSD");
        near(c.right_psd, density * yy / xx, "right PSD");
        const auto cross = density * xy / xx;
        const auto phase = -turn * k / n;
        check(std::hypot(c.cross_real - cross * std::cos(phase),
                         c.cross_imag - cross * std::sin(phase)) < 2e-12L * cross, "complex density");
        near(c.coherence.value(), xy * xy / (xx * yy), "squared coherence");
        near(c.phase_deg.value(), k == half ? 180.0L : -360.0L * k / n, "delay phase");
    }
    near(spectral_features(summary, m, rate, 0, half).band_power, mean, "summary mean square");
    unsigned next = 0;
    for (std::size_t row = 0; row < bands.size(); ++row) {
        const auto band = bands.at(row);
        check(band.first_bin == next && band.max_frame == 2, "octave span or maximum");
        next = band.last_bin + 1;
        const auto copies = 2 * (next - band.first_bin) - (band.first_bin == 0) - (band.last_bin == half);
        near(band.mean_power, mean * copies / n, "octave mean");
        near(band.max_power, .25L * copies / (n * energy), "octave maximum");
    }
    check(next == half + 1, "incomplete octave coverage");
}

// Compare integrated auto- and cross-spectra against the windowed samples
// directly, including DC, alternating samples and a partial final frame.
void parseval(unsigned m, unsigned n) {
    Spectrum spectrum(n, m);
    Coherence coherence(n, rate, 0, n / 2, m);
    Samples x(m), y(m);
    SpectrumData a, b;
    long double xx = 0, xy = 0, ww = 0;
    for (unsigned t = 0; t < 3; ++t) {
        const unsigned valid = t == 2 ? m - 5 : m;
        for (unsigned i = 0; i < m; ++i) {
            const auto w = (1 - std::cos(turn * i / m)) / 2;
            x[i] = i < valid ? .2 + .4 * std::sin(.31 * i + t) + (i % 2 ? .3 : -.3) : 0.;
            y[i] = i < valid ? .21 * std::cos(.72 * i - t) - .5 * x[i] : 0.;
            xx += w * w * x[i] * x[i];
            xy += w * w * x[i] * y[i];
            ww += w * w;
        }
        spectrum.coefficients(x, a);
        spectrum.coefficients(y, b);
        coherence.update(a, b);
    }
    long double auto_sum = 0, cross_sum = 0;
    for (unsigned k = 0; k <= n / 2; ++k) {
        const auto c = coherence.at(k);
        auto_sum += c.left_psd;
        cross_sum += c.cross_real;
    }
    near(static_cast<double>(auto_sum * rate / n), xx / ww, "integrated auto-spectrum");
    near(static_cast<double>(cross_sum * rate / n), xy / ww, "integrated cross-spectrum");
}

void correlation(unsigned m) {
    DelayMeter delay(m, m / 2);
    for (unsigned valid : {m, m - 3, m}) {
        Samples left(m, .5), right(m, .75);
        const auto lag = valid / 2;
        // A zero-mean two-sample pulse, inverted in the delayed channel.
        constexpr auto bit = 0x1p-31;
        left[1] += bit;
        left[2] -= bit;
        right[1 + lag] -= bit;
        right[2 + lag] += bit;
        if (valid < m) left[valid] = right[valid] = -1;
        for (int sign : {1, -1}) {
            const auto d = delay.measure(left, right, valid);
            check(d.limit == lag && d.lag == sign * static_cast<int>(lag), "linear delay endpoint");
            near(d.correlation.value(), -1, "signed delay");
            near(d.runner_up.value(), .5, "neighbor delay");
            left.swap(right);
        }
    }

    PitchDetector detector(m, rate, 2.0 * rate / m, rate / 4.0, .95);
    Samples tone(m);
    for (unsigned period : {5u, m / 2, 7u, 5u}) {
        for (unsigned i = 0; i < m; ++i) {
            tone[i] = static_cast<double>(.12L + .6L * std::sin(turn * (i % period) / period));
        }
        const auto exact = detector.analyze(tone);
        check(exact && exact->clarity == 1 && exact->hz == static_cast<double>(rate) / period,
              "exact repeated pitch");
    }
    // Incorrect FFT normalization can clip NSDF to 1 on imperfect repeats.
    tone.back() += .15;
    const auto imperfect = detector.analyze(tone);
    check(imperfect && imperfect->clarity < 1, "imperfect repeat clipped to unit NSDF");
    // Direct lag sums and an independent cosine fit at lag 5. The last
    // sample perturbation shifts the fitted period, especially at M = 18.
    const auto mean = std::accumulate(tone.begin(), tone.end(), 0.0L) / m;
    const auto nsdf = [&](unsigned lag) {
        long double dot = 0, energy = 0;
        for (unsigned i = lag; i < m; ++i) {
            const auto a = tone[i - lag] - mean, b = tone[i] - mean;
            dot += a * b;
            energy += a * a + b * b;
        }
        return 2 * dot / energy;
    };
    const auto angle = std::acos(nsdf(1));
    const auto x = (2 * nsdf(5) - nsdf(4) - nsdf(6)) / (2 - 2 * std::cos(angle));
    const auto y = (nsdf(6) - nsdf(4)) / (2 * std::sin(angle));
    near(imperfect->hz, rate / (5 + std::atan2(y, x) / angle), "interpolated frequency");
    near(imperfect->clarity, nsdf(5) - x + std::hypot(x, y), "direct NSDF clarity");
}
}  // namespace

int main() {
    struct Grid { unsigned window, fft; };
    for (Grid g : {Grid{18, 32}, {30, 32}, {48, 256}, {400, 512}, {480, 512}, {1102, 2048}}) {
        impulses(g.window, g.fft);
        parseval(g.window, g.fft);
        correlation(g.window);
    }
    std::cout << "Even-window signal tests passed\n";
}
