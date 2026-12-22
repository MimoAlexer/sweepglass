#include "spectrum.hpp"

#include <algorithm>
#include <cmath>
#include <iostream>
#include <limits>
#include <random>
#include <stdexcept>
#include <string>
#include <vector>

namespace {

using sweepglass::peaks;
using sweepglass::Spectrum;

void check(bool passed, const std::string& message) {
    if (!passed) {
        throw std::runtime_error(message);
    }
}

// Independent, quadratic reference. Use sin^2 for the Hann, measure its
// gain by summation, and accumulate each sine/cosine projection directly.
std::vector<double> direct_dft(const std::vector<double>& samples,
                               std::vector<std::complex<double>>& coefficients) {
    const std::size_t n = samples.size();
    const long double delta = std::acos(-1.0L) / static_cast<long double>(n);
    std::vector<long double> windowed(n);
    long double gain = 0.0L;
    for (std::size_t t = 0; t < n; ++t) {
        const long double s = std::sin(delta * t);
        windowed[t] = samples[t] * s * s;
        gain += s * s;
    }

    std::vector<double> expected(n / 2 + 1);
    coefficients.resize(expected.size());
    for (std::size_t k = 0; k <= n / 2; ++k) {
        long double re = 0.0L;
        long double im = 0.0L;
        for (std::size_t t = 0; t < n; ++t) {
            const long double angle = 2.0L * delta * k * t;
            re += windowed[t] * std::cos(angle);
            im -= windowed[t] * std::sin(angle);
        }
        const int copies = k == 0 || k == n / 2 ? 1 : 2;
        expected[k] = static_cast<double>(copies * std::hypot(re, im) / gain);
        coefficients[k] = {static_cast<double>(copies * re / gain),
                           static_cast<double>(copies * im / gain)};
    }
    return expected;
}

void compare_frames() {
    std::mt19937 generator(813);
    std::uniform_real_distribution<double> sample(-1.0, 1.0);
    double worst = 0.0, complex_worst = 0.0;
    std::size_t checked = 0;
    for (std::size_t n = 16; n <= 256; n *= 2) {
        Spectrum spectrum(n);
        std::vector<double> frame(n);
        for (int trial = 0; trial < 4; ++trial) {
            std::generate(frame.begin(), frame.end(), [&]() { return sample(generator); });
            std::vector<std::complex<double>> reference, coefficients;
            const auto expected = direct_dft(frame, reference);
            spectrum.coefficients(frame, coefficients);
            check(reference.size() == coefficients.size(), "wrong complex bin count");
            const auto& actual = spectrum.analyze(frame);
            check(actual.size() == expected.size(), "wrong one-sided bin count");
            for (std::size_t k = 0; k < expected.size(); ++k) {
                const double error = std::abs(expected[k] - actual[k]);
                check(error <= 2e-13, "DFT mismatch at N=" + std::to_string(n) +
                                      " bin " + std::to_string(k));
                worst = std::max(worst, error);
                const auto residual = std::abs(reference[k] - coefficients[k]);
                check(residual <= 2e-13, "complex DFT mismatch");
                complex_worst = std::max(complex_worst, residual);
                ++checked;
            }
        }
    }
    std::cout << "Complex DFT: " << checked << " bins, max phasor error " << complex_worst << '\n';
    std::cout << "Reference DFT: " << checked << " bins, max absolute error " << worst << '\n';
}

void check_tones() {
    const double pi = std::acos(-1.0);
    for (std::size_t n = 16; n <= 65536; n *= 2) {
        Spectrum spectrum(n);
        std::vector<double> frame(n);
        for (std::size_t bin : {std::size_t{0}, n / 8, n / 2}) {
            for (std::size_t i = 0; i < n; ++i) {
                const double cycles = static_cast<double>(i % 8) * static_cast<double>(bin) /
                                      static_cast<double>(n);
                frame[i] = 0.75 * std::cos(2.0 * pi * cycles);
            }
            const auto& spectrum_bins = spectrum.analyze(frame);
            check(std::abs(spectrum_bins[bin] - 0.75) <= 2e-13, "tone amplitude");
            const auto found = peaks(spectrum_bins, 3, 1e-10);
            check(found.size() == 1 && found[0].bin == bin, "tone peak location");
        }

        std::fill(frame.begin(), frame.end(), 0.0);
        frame[0] = 1.0;  // A periodic Hann zeroes the first sample exactly.
        check(peaks(spectrum.analyze(frame), 10, 0.0).empty(), "nonzero silent frame");
    }
}

void check_ranking() {
    const std::vector<double> mixed{0.25, 0.1, 0.4, 0.4, 0.1, 0.8, 0.0, 0.4, 0.1, 0.3};
    const auto top = peaks(mixed, 3, 0.4);
    check(top.size() == 3 && top[0].bin == 5 && top[1].bin == 2 && top[2].bin == 7,
          "inclusive floor, plateau or tie ordering");
    const auto best = peaks(mixed, 2, 0.0);
    check(best.size() == 2 && best[0].bin == 5 && best[1].bin == 2, "bounded ranking");
    const auto ends = peaks({0.5, 0.25, 0.25, 0.75}, 9, 0.1);
    check(ends.size() == 2 && ends[0].bin == 3 && ends[1].bin == 0, "edge maxima");
    const auto flat = peaks({0.5, 0.5, 0.5}, 2, 0.5);
    check(flat.size() == 1 && flat[0].bin == 0, "fully flat plateau");
    const double close = 1.0 - 8.0 * std::numeric_limits<double>::epsilon();
    const auto near = peaks({close, 1.0, 0.0, 1.0, close}, 3, 0.5);
    check(near.size() == 2 && near[0].bin == 0 && near[1].bin == 4 &&
          near[1].amplitude == close, "endpoint roundoff");
    const auto strict = peaks({close, 1.0, 0.0, 1.0, close}, 3, 1.0);
    check(strict.size() == 2 && strict[0].bin == 1 && strict[1].bin == 3, "strict floor");
    check(peaks({}, 1, 0.0).empty() && peaks(mixed, 0, 0.0).empty(), "empty selection");
}

void check_grid_padding() {
    std::mt19937 generator(271828);
    std::uniform_real_distribution<double> sample(-1.0, 1.0);
    long double worst = 0;
    std::size_t layouts = 0;
    for (std::size_t m = 16; m <= 65536; m *= 2) {
        Spectrum ordinary(m);
        std::vector<double> x(m);
        std::generate(x.begin(), x.end(), [&]() { return sample(generator); });
        std::vector<std::complex<double>> reference, actual;
        ordinary.coefficients(x, reference);
        long double weighted = 0, weights = 0;
        for (std::size_t t = 0; t < m; ++t) {
            const auto s = std::sin(std::acos(-1.0L) * t / m);
            const auto w2 = s * s * s * s;
            weighted += w2 * x[t] * x[t];
            weights += w2;
        }
        for (std::size_t n = m; n <= 65536; n *= 2) {
            Spectrum padded(n, m);
            padded.coefficients(x, actual);
            const auto stride = n / m;
            for (std::size_t k = 0; k < reference.size(); ++k) {
                check(std::abs(reference[k] - actual[k * stride]) < 2e-13,
                      "zero padding changed a shared complex coefficient");
            }
            long double integrated = 0;
            for (std::size_t k = 0; k < actual.size(); ++k) {
                const auto a = static_cast<long double>(std::abs(actual[k]));
                integrated += a * a * (k == 0 || k == n / 2 ? 2 : 1);
            }
            integrated /= 3.0L * stride;
            worst = std::max(worst, std::abs(integrated - weighted / weights));
            check(std::abs(integrated - weighted / weights) < 2e-13, "padded energy mismatch");
            const auto& silent = padded.analyze(std::vector<double>(m, 0.0));
            check(std::all_of(silent.begin(), silent.end(), [](double a) { return a == 0.0; }),
                  "stale bins after a padded transform");
            ++layouts;
        }
    }
    std::cout << "Hann window/FFT pairs: " << layouts << ", max power error " << worst << '\n';
}

void check_sizes() {
    for (std::size_t n : {0u, 8u, 17u, 96u, 131072u}) {
        try {
            Spectrum invalid(n);
            throw std::runtime_error("invalid FFT size accepted");
        } catch (const std::invalid_argument&) {
        }
    }
    Spectrum spectrum(16);
    for (std::size_t n : {15u, 17u}) {
        try {
            spectrum.analyze(std::vector<double>(n));
            throw std::runtime_error("invalid frame length accepted");
        } catch (const std::invalid_argument&) {
        }
    }
}

}  // namespace

int main() {
    try {
        check_sizes();
        compare_frames();
        check_tones();
        check_grid_padding();
        check_ranking();
        std::cout << "Spectrum tests passed\n";
    } catch (const std::exception& error) {
        std::cerr << "Spectrum test failed: " << error.what() << '\n';
        return 1;
    }
}
