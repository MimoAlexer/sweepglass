#include "band_frame.hpp"

#include <algorithm>
#include <cmath>
#include <iostream>
#include <limits>
#include <random>
#include <stdexcept>

namespace {

using sweepglass::BandFrame;
using Samples = std::vector<double>;
const long double tau = 2 * std::acos(-1.0L);

void check(bool pass, const char* message) {
    if (!pass) throw std::runtime_error(message);
}

double hann(std::size_t i, std::size_t n) {
    return static_cast<double>((1 - std::cos(tau * i / n)) / 2);
}

// Evaluate sine and cosine projections directly in natural frequency order.
// Only distinct nonnegative frequencies are summed. For an interior bin,
// the negative-frequency partner contributes the same real projection.
Samples direct(const Samples& input, unsigned first, unsigned last) {
    const auto n = input.size();
    std::vector<long double> result(n);
    for (unsigned k = first; k <= last; ++k) {
        long double cosine = 0, sine = 0;
        for (std::size_t i = 0; i < n; ++i) {
            const long double x = static_cast<long double>(input[i]) * hann(i, n);
            const long double angle = tau * ((i * k) % n) / n;
            cosine += x * std::cos(angle);
            sine += x * std::sin(angle);
        }
        const int copies = (k == 0 || k == n / 2) ? 1 : 2;
        for (std::size_t i = 0; i < n; ++i) {
            const long double angle = tau * ((i * k) % n) / n;
            result[i] += copies * (cosine * std::cos(angle) + sine * std::sin(angle));
        }
    }
    Samples out(n);
    for (std::size_t i = 0; i < n; ++i) {
        out[i] = static_cast<double>(result[i] * hann(i, n) / n);
    }
    return out;
}

void check_reference() {
    std::mt19937 rng(150);
    std::uniform_real_distribution<double> sample(-1, 1);
    double worst = 0;
    for (unsigned n : {16u, 32u}) {
        Samples input(n);
        for (unsigned first = 0; first <= n / 2; ++first) {
            for (unsigned last = first; last <= n / 2; ++last) {
                BandFrame frame(n, first, last);
                for (auto& x : input) x = sample(rng);
                const auto reference = direct(input, first, last);
                const auto& actual = frame.apply(input);
                check(actual.size() == n && frame.weights().size() == n, "frame lengths");
                for (std::size_t i = 0; i < n; ++i) {
                    const double error = std::abs(actual[i] - reference[i]);
                    check(error < 1e-14, "direct band projection");
                    worst = std::max(worst, error);
                }
                const auto* buffer = actual.data();
                const auto& zero = frame.apply(Samples(n, 0));
                check(zero.data() == buffer, "output buffer changed");
                check(std::all_of(zero.begin(), zero.end(), [](double x) { return x == 0; }),
                      "residue from previous frame");
            }
        }
    }
    std::cout << "Direct DFT, 198 contiguous bands, max error " << worst << '\n';
}

void check_complements() {
    std::mt19937 rng(817);
    std::uniform_real_distribution<double> sample(-1, 1);
    double worst = 0;
    for (unsigned n = 16; n <= 65536; n *= 2) {
        Samples input(n);
        for (auto& x : input) x = sample(rng);
        const auto split = n / 5;
        BandFrame full(n, 0, n / 2), low(n, 0, split), high(n, split + 1, n / 2);
        const auto& raw = full.apply(input);
        const auto& a = low.apply(input);
        const auto& b = high.apply(input);
        check(low.weights() == full.weights() && high.weights() == full.weights(),
              "normalization differs across masks");
        check(full.weights()[0] == 0 && full.weights()[n / 2] == 1 &&
              full.weights()[n - 1] > 0, "periodic Hann endpoints");
        for (std::size_t i = 0; i < n; ++i) {
            const double w = hann(i, n);
            check(std::abs(full.weights()[i] - w * w) < 2e-15, "squared Hann weights");
            check(std::abs(raw[i] - w * w * input[i]) < 2e-15, "full pass");
            const double error = std::abs(a[i] + b[i] - raw[i]);
            check(error < 1e-14, "complementary filter sum");
            worst = std::max(worst, error);
        }
    }
    std::cout << "Complementary bands, 13 FFT sizes, max error " << worst << '\n';
}

void check_tones() {
    constexpr unsigned n = 128;
    for (unsigned k : {0u, 13u, n / 2}) {
        Samples input(n);
        for (unsigned i = 0; i < n; ++i) {
            if (k == 0) input[i] = 1;
            else if (k == n / 2) input[i] = i % 2 ? -1 : 1;
            else input[i] = static_cast<double>(std::cos(tau * i * k / n + 0.63L));
        }
        BandFrame center(n, k, k);
        BandFrame neighbors(n, k ? k - 1 : 0, std::min(k + 1, n / 2));
        BandFrame stop(n, 30, 36);
        const auto& a = center.apply(input);
        const auto& b = neighbors.apply(input);
        const auto& c = stop.apply(input);
        for (unsigned i = 0; i < n; ++i) {
            const auto w = hann(i, n);
            check(std::abs(a[i] - w * input[i] / 2) < 2e-14, "single-bin tone gain");
            check(std::abs(b[i] - w * w * input[i]) < 2e-14, "complete tone lobe");
            check(std::abs(c[i]) < 2e-14, "out-of-band tone");
        }
    }
    // Retain overshoot through overlap-add. Clipping individual windows
    // would corrupt the sum before its final normalization.
    Samples step(n, -1);
    step[n / 2] = 1;
    BandFrame reject_dc(n, 1, n / 2);
    check(std::abs(reject_dc.apply(step)[n / 2] - (1.5 - 2.0 / n)) < 1e-14,
          "premature peak clipping");
}

template<class Function>
void rejects(Function fn) {
    try {
        fn();
    } catch (const std::invalid_argument&) {
        return;
    }
    throw std::runtime_error("invalid band filter input accepted");
}

void check_subtraction() {
    // A unit impulse at the Hann maximum has power one in every raw bin.
    // An all-bin gain also checks that DC and Nyquist are applied only once.
    for (unsigned fft : {16u, 1024u, 65536u}) {
        const auto window = std::min(fft, 1024u);
        Samples input(window), reference(fft / 2 + 1, .75);
        input[window / 2] = 1;
        BandFrame frame(fft, 0, fft / 2, window, {&reference, 1, .25});
        std::fill(reference.begin(), reference.end(), 0.0);
        const auto& recovered = frame.apply(input);
        for (unsigned j = 0; j < window; ++j) {
            check(std::abs(recovered[j] - .5 * input[j]) < 1e-14, "wrong conjugate noise gain");
        }
        for (const auto k : {0u, fft / 2}) {
            reference[k] = 100;
            BandFrame single(fft, k, k, window, {&reference, 1, .25});
            const auto& result = single.apply(input);
            check(std::abs(result[window / 2] * fft - .25) < 1e-12, "endpoint attenuation");
        }
    }
    Samples bad(8);
    rejects([&] { BandFrame test(16, 0, 8, 16, {&bad, 1, .25}); });
    bad.push_back(-1);
    rejects([&] { BandFrame test(16, 0, 8, 16, {&bad, 1, .25}); });
    bad.back() = 0;
    rejects([&] { BandFrame test(16, 0, 8, 16, {&bad, -1, .25}); });
}

void check_invalid() {
    for (unsigned n : {0u, 8u, 31u, 96u, 131072u}) {
        rejects([&] { BandFrame invalid(n, 0, 0); });
    }
    rejects([] { BandFrame invalid(16, 5, 4); });
    rejects([] { BandFrame invalid(16, 0, 9); });
    for (unsigned first : {0u, 3u}) {
        BandFrame frame(16, first, 8);
        rejects([&] { frame.apply(Samples(15)); });
        rejects([&] { frame.apply(Samples(17)); });
        for (double x : {-1.1, 1.1, std::numeric_limits<double>::infinity(),
                         std::numeric_limits<double>::quiet_NaN()}) {
            Samples input(16);
            input[0] = x;
            rejects([&] { frame.apply(input); });
        }
        Samples impulse(16);
        impulse[0] = 1;
        check(frame.apply(impulse) == Samples(16), "zero-weight impulse");
    }
}

}  // namespace

int main() {
    try {
        check_reference();
        check_complements();
        check_tones();
        check_subtraction();
        check_invalid();
        std::cout << "Band frame tests passed\n";
    } catch (const std::exception& error) {
        std::cerr << "Band frame test failed: " << error.what() << '\n';
        return 1;
    }
}
