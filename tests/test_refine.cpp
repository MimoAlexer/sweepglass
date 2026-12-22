#include "refine.hpp"
#include "spectrum.hpp"

#include <algorithm>
#include <cmath>
#include <iostream>
#include <limits>
#include <stdexcept>
#include <vector>

namespace {

using sweepglass::HannEstimator;
using sweepglass::Spectrum;
const double pi = std::acos(-1.0);

void check(bool passed, const char* message) {
    if (!passed) {
        throw std::runtime_error(message);
    }
}

void check_exact_lobe() {
    // Direct complex projections isolate the positive-frequency lobe. At
    // N=16 even the continuous Hann approximation has measurable bias.
    constexpr std::size_t n = 16;
    constexpr std::size_t k = 4;
    const HannEstimator estimator(n);
    for (double d : {-0.499, -0.317, -1e-10, 0.0, 1e-10, 0.073, 0.41, 0.499}) {
        std::vector<double> bins(n / 2 + 1);
        for (std::size_t j = k - 1; j <= k + 1; ++j) {
            double re = 0.0;
            double im = 0.0;
            for (std::size_t i = 0; i < n; ++i) {
                const double t = static_cast<double>(i) / n;
                const double wave = std::sin(pi * t);
                const double weight = 2.0 * wave * wave / n;
                const double angle = 2.0 * pi * (k + d - static_cast<double>(j)) * t;
                re += weight * std::cos(angle);
                im += weight * std::sin(angle);
            }
            bins[j] = std::hypot(re, im);
        }
        const auto fit = estimator.estimate(bins, k);
        check(fit && std::abs(fit->offset - d) < 3e-14, "finite Hann frequency");
        check(std::abs(fit->amplitude - 1.0) < 3e-14, "finite Hann amplitude");
    }
}

void check_pcm_tones() {
    double frequency_error = 0.0;
    double level_error = 0.0;
    std::size_t count = 0;
    for (std::size_t n = 16; n <= 65536; n *= 2) {
        const HannEstimator estimator(n);
        Spectrum spectrum(n);
        std::vector<double> frame(n);
        for (std::size_t k : {std::size_t{3}, n / 4, n / 2 - 3}) {
            for (double d : {-0.49, -0.23, 0.0, 0.28, 0.49}) {
                for (double phase : {0.0, 0.59, 1.37}) {
                    const double rate = (static_cast<double>(k) + d) / static_cast<double>(n);
                    constexpr double level = 0.625;
                    for (std::size_t i = 0; i < n; ++i) {
                        const double x = level * std::cos(2.0 * pi * rate *
                                                          static_cast<double>(i) + phase);
                        frame[i] = std::round(32768.0 * x) / 32768.0;
                    }
                    const auto& bins = spectrum.analyze(frame);
                    const auto fit = estimator.estimate(bins, k);
                    check(fit.has_value(), "rejected isolated PCM16 tone");
                    frequency_error = std::max(frequency_error, std::abs(fit->offset - d));
                    level_error = std::max(level_error, std::abs(fit->amplitude / level - 1.0));
                    ++count;
                }
            }
        }
    }
    check(frequency_error < 0.002, "PCM16 frequency accuracy");
    check(level_error < 0.0022, "PCM16 amplitude accuracy");
    std::cout << "Hann estimates: " << count << " PCM16 tones, max bin error "
              << frequency_error << ", max relative amplitude error " << level_error << '\n';
}

void check_gates() {
    constexpr std::size_t n = 64;
    const HannEstimator estimator(n);
    const auto fit = [&estimator](double l, double c, double r) {
        std::vector<double> bins(n / 2 + 1);
        bins[7] = l;
        bins[8] = c;
        bins[9] = r;
        return estimator.estimate(bins, 8);
    };
    check(!fit(0, 0, 0), "silence");
    check(!fit(1.1, 1.0, 0.5), "non-maximum");
    check(!fit(0.6, 1.0, 0.6), "wrong lobe shape");
    check(!fit(0.197, 1.0, 1.0), "excessive offset");
    const auto near = fit(0.199, 1.0, 1.0);
    check(near && near->offset == 0.5, "half-bin clamp");
    const auto tiny = fit(5e-241, 1e-240, 5e-241);
    check(tiny && tiny->offset == 0 && tiny->amplitude == 1e-240, "small finite peak");
    check(!fit(std::numeric_limits<double>::quiet_NaN(), 1.0, 0.5), "non-finite neighbor");
    check(!fit(0.5, std::numeric_limits<double>::infinity(), 0.5), "non-finite peak");

    std::vector<double> bins(n / 2 + 1);
    for (std::size_t k : {std::size_t{0}, std::size_t{1}, std::size_t{2},
                          n / 2 - 2, n / 2 - 1, n / 2}) {
        std::fill(bins.begin(), bins.end(), 0.5);
        bins[k] = 1.0;
        check(!estimator.estimate(bins, k), "edge exclusion");
    }
    check(!estimator.estimate(bins, std::numeric_limits<std::size_t>::max()), "bad index");
    check(!estimator.estimate({}, 3), "wrong spectrum size");
    try {
        HannEstimator invalid(31);
        throw std::runtime_error("invalid window accepted");
    } catch (const std::invalid_argument&) {
    }

    // The weaker tone two bins above the stronger one distorts its right side.
    Spectrum spectrum(n);
    std::vector<double> frame(n);
    for (std::size_t i = 0; i < n; ++i) {
        const double t = 2.0 * pi * static_cast<double>(i) / n;
        frame[i] = 0.6 * std::cos(11.0 * t) + 0.3 * std::cos(13.0 * t);
    }
    const auto& mixed = spectrum.analyze(frame);
    check(mixed[11] > mixed[10] && mixed[11] > mixed[12], "mixed fixture peak");
    check(!estimator.estimate(mixed, 11), "accepted distorted lobe");
}


// Direct projections of the five positions the estimator can read. No FFT
// is used. The N-M trailing zeros contribute nothing to the sums.
std::vector<double> projected(std::size_t n, std::size_t m, std::size_t k,
                              double offset, double phase, bool real) {
    const auto stride = n / m;
    const auto turn = 2 * std::acos(-1.0L);
    std::vector<double> bins(n / 2 + 1);
    for (const auto j : {k - stride, k - 1, k, k + 1, k + stride}) {
        long double re = 0, im = 0;
        for (std::size_t i = 0; i < m; ++i) {
            const auto w = (1 - std::cos(turn * i / m)) / 2;
            const auto time = turn * i / n;
            const auto angle = (static_cast<long double>(k) + offset) * time + phase;
            const auto x = 0.625L * std::cos(angle);
            const auto y = real ? 0.0L : 0.625L * std::sin(angle);
            const auto c = std::cos(j * time), s = std::sin(j * time);
            re += w * (x * c + y * s);
            im += w * (y * c - x * s);
        }
        bins[j] = static_cast<double>(std::hypot(re, im) * (real ? 4 : 2) / m);
    }
    return bins;
}

void check_padding() {
    struct Layout { std::size_t fft, window; };
    double analytic_error = 0, real_error = 0, gain_error = 0;
    std::size_t real_count = 0;
    for (Layout layout : {Layout{32, 16}, {128, 32}, {512, 64}, {2048, 64},
                          {16384, 256}, {65536, 128}, {65536, 16}}) {
        const auto n = layout.fft, m = layout.window, stride = n / m;
        const HannEstimator estimator(n, m);
        for (double offset : {-0.499, -0.31, 0.0, 1e-10, 0.18, 0.499}) {
            const auto k = n / 4 + stride / 3;
            const auto bins = projected(n, m, k, offset, 0.4, false);
            const auto fit = estimator.estimate(bins, k);
            check(fit.has_value(), "rejected padded analytic lobe");
            analytic_error = std::max(analytic_error, std::abs(fit->offset - offset));
            check(std::abs(fit->amplitude - 0.625) < 3e-14, "padded finite Hann gain");
        }
        std::vector<std::size_t> centers{n / 4};
        if (m >= 64) centers.push_back(n / 4 + stride / 3);
        if (stride <= 16) {
            centers.push_back(3 * stride);
            centers.push_back(n / 2 - 3 * stride);
        }
        for (const auto k : centers) {
            for (double offset : {-0.43, -0.24, 0.0, 0.31, 0.43}) {
                for (double phase : {0.0, 0.59, 1.37}) {
                    const auto bins = projected(n, m, k, offset, phase, true);
                    const auto fit = estimator.estimate(bins, k);
                    check(fit.has_value(), "rejected isolated real padded tone");
                    real_error = std::max(real_error, std::abs(fit->offset - offset));
                    gain_error = std::max(gain_error, std::abs(fit->amplitude / 0.625 - 1));
                    ++real_count;
                }
            }
        }
    }
    std::cout << "Padded Hann estimates: max analytic bin error " << analytic_error
              << ", " << real_count << " real projections, max displayed bin error "
              << real_error << ", max relative amplitude error " << gain_error << '\n';
    check(analytic_error < 2e-12, "padded analytic frequency accuracy");
    check(real_error < 0.002, "padded real frequency accuracy");
    check(gain_error < 0.0022, "padded real amplitude accuracy");
}

void check_padded_gates() {
    constexpr std::size_t n = 256, m = 32, stride = n / m, k = 61;
    const HannEstimator estimator(n, m);
    for (std::size_t width : {1u, 8u, 17u, 47u, 512u}) {
        try {
            HannEstimator invalid(n, width);
            throw std::runtime_error("invalid padded window accepted");
        } catch (const std::invalid_argument&) {
        }
    }
    const auto guard = 3 * stride;
    for (auto i : {guard - 1, guard, n / 2 - guard, n / 2 - guard + 1}) {
        const auto bins = projected(n, m, i, 0.2, 0.1, false);
        check(estimator.estimate(bins, i).has_value() == (i == guard || i == n / 2 - guard),
              "three-natural-bin edge guard");
    }
    for (auto i : {k - 1, k + 1, k - stride, k + stride}) {
        auto bins = projected(n, m, k, 0, 0, false);
        for (double bad : {1.0, -1.0, std::numeric_limits<double>::quiet_NaN()}) {
            bins[i] = bad;
            check(!estimator.estimate(bins, k), "invalid padded neighbor");
        }
    }
    for (double offset : {-0.503, -0.501, 0.501, 0.503}) {
        auto bins = projected(n, m, k, offset, 0, false);
        // Force a local maximum to exercise the distinct offset gate.
        bins[k - 1] = bins[k + 1] = bins[k] * 0.999;
        const auto fit = estimator.estimate(bins, k);
        if (std::abs(offset) > 0.502) {
            check(!fit, "padded offset too far from measured peak");
        } else {
            check(fit && fit->offset == std::copysign(0.5, offset), "padded half-bin clamp");
        }
    }
    // At extreme padding the negative-frequency image of a real tone can
    // shift the measured peak. A plausible three-point shape alone cannot
    // justify an estimate at a displayed bin on that slope.
    constexpr std::size_t dense_n = 16384, dense_m = 16, edge = 3 * dense_n / dense_m;
    const auto slope = projected(dense_n, dense_m, edge, 0, 0, true);
    check(slope[edge] < std::max(slope[edge - 1], slope[edge + 1]), "mirror slope fixture");
    check(!HannEstimator(dense_n, dense_m).estimate(slope, edge), "padded mirror nonmaximum");

    const auto bins = projected(n, n, k, 0.25, 0, false);
    const auto implicit = HannEstimator(n).estimate(bins, k);
    const auto zero = HannEstimator(n, 0).estimate(bins, k);
    const auto full = HannEstimator(n, n).estimate(bins, k);
    check(implicit && zero && full && implicit->offset == zero->offset &&
          implicit->offset == full->offset && implicit->amplitude == zero->amplitude &&
          implicit->amplitude == full->amplitude, "default and explicit full window");
}

}  // namespace

int main() {
    try {
        check_exact_lobe();
        check_pcm_tones();
        check_gates();
        check_padding();
        check_padded_gates();
        std::cout << "Refinement tests passed\n";
    } catch (const std::exception& error) {
        std::cerr << "Refinement test failed: " << error.what() << '\n';
        return 1;
    }
}
