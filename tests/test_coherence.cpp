#include "coherence.hpp"

#include <algorithm>
#include <cmath>
#include <iostream>
#include <limits>
#include <random>
#include <stdexcept>

namespace {

using sweepglass::Coherence;
using Spectrum = std::vector<std::complex<double>>;
constexpr double tol = 256 * std::numeric_limits<double>::epsilon();

void check(bool pass, const char* message) {
    if (!pass) throw std::runtime_error(message);
}

void near(double actual, double expected, const char* message) {
    check(std::abs(actual - expected) <= 2e-14 * std::abs(expected), message);
}

void check_scale_and_phase() {
    Coherence c(16, 96, 0, 8);  // 6 Hz per bin.
    Spectrum l(9), r(9);
    l[0] = 0.75;
    r[0] = -0.375;
    l[1] = {0.375, 0.5};
    r[1] = {0.25, -0.1875};  // Half gain and a quarter-cycle lag.
    l[2] = 0.25;
    r[2] = std::polar(0.75, 2 * std::acos(-1.0) / 3);
    l[8] = r[8] = 0.5;
    c.update(l, r);
    check(c.frames() == 1, "frame count");
    const auto dc = c.at(0), ny = c.at(8), lag = c.at(1);
    near(dc.left_psd, 0.0625, "DC density");
    near(dc.right_psd, 0.015625, "right DC density");
    near(dc.cross_real, -0.03125, "opposite DC cross density");
    near(ny.cross_real, 0.25 / 9, "Nyquist density");
    check(dc.phase_deg == 180 && ny.phase_deg == 0, "endpoint phase");
    check(!dc.coherence && !ny.coherence && !lag.coherence, "one-frame coherence");
    near(lag.left_psd, 0.390625 / 18, "interior density");
    near(lag.right_psd, 0.390625 / 72, "scaled right density");
    near(lag.cross_imag, -0.390625 / 36, "cross imaginary sign");
    check(lag.cross_real == 0 && lag.phase_deg == -90, "right lag phase");
    near(c.at(2).phase_deg.value(), 120, "principal right lead phase");
    c.update(l, r);
    near(c.at(1).coherence.value(), 1, "coherent pair");
    check(c.at(1).left_psd == lag.left_psd && c.at(1).cross_imag == lag.cross_imag,
          "mean over repeated frames");
    const auto empty = c.at(7);
    check(!empty.coherence && !empty.phase_deg && empty.left_psd == 0 &&
          empty.right_psd == 0 && empty.cross_real == 0 && empty.cross_imag == 0,
          "empty bin densities");
}

void check_cancellation() {
    Coherence c(16, 16, 1, 6);
    Spectrum l(9, 1), r(9, 1);
    r[4] = {-1, -tol / 2};
    r[5] = {1, tol / 2};
    r[6] = {-1, -4 * tol};
    c.update(l, r);
    r[1] = -1;
    r[2] = -1 + tol;
    r[3] = -1 + 4 * tol;
    c.update(l, r);
    check(c.at(1).coherence == 0 && !c.at(1).phase_deg, "exact phase cancellation");
    check(c.at(2).coherence.value() > 0 && !c.at(2).phase_deg, "weak cross phase");
    check(c.at(3).phase_deg == 0, "resolved cross phase");
    check(c.at(4).phase_deg == 180 && c.at(5).phase_deg == 0, "real phase snapping");
    check(c.at(4).cross_imag < 0 && c.at(5).cross_imag > 0, "preserve raw densities");
    check(c.at(6).phase_deg.value() < -179, "outside negative-real tolerance");

    Coherence residual(16, 16, 1, 1);
    const double tiny = std::ldexp(1.0, -100);
    for (double x : {1.0, tiny, -1.0}) {
        r[1] = {x, -x};
        residual.update(l, r);
    }
    const auto b = residual.at(1);
    near(b.cross_real, tiny / 9, "compensated real residual");
    near(b.cross_imag, -tiny / 9, "compensated imaginary residual");
    near(b.coherence.value(), tiny * tiny / 6, "tiny nonzero coherence");
    check(!b.phase_deg, "unresolved residual phase");
}

void check_resolution() {
    Coherence full(16, 16000, 0, 8), cropped(16, 16000, 2, 5);
    Spectrum l(9), r(9);
    l[2] = 0.875 * tol;
    l[3] = tol;
    l[4] = std::nextafter(tol, 1.0);
    l[5] = 1e-9;
    r[2] = r[3] = r[4] = 1e-120;
    r[5] = 0.5 * tol * 1e-120;
    // Strongest left bin moves between frames. Summing per-frame maxima
    // sets a different floor than the maximum over per-bin sums.
    for (unsigned peak : {0u, 8u}) {
        l[peak] = 1;
        full.update(l, r);
        cropped.update(l, r);
        l[peak] = 0;
    }
    for (unsigned k = 2; k <= 5; ++k) {
        const auto a = full.at(k), b = cropped.at(k);
        check(a.left_psd == b.left_psd && a.right_psd == b.right_psd &&
              a.cross_real == b.cross_real && a.cross_imag == b.cross_imag &&
              a.coherence == b.coherence && a.phase_deg == b.phase_deg,
              "cropping changed bin statistics");
        check(b.left_psd > 0 && b.right_psd > 0 && b.cross_real > 0, "weak densities lost");
        if (k == 4) {
            near(b.coherence.value(), 1, "above resolution threshold");
            check(b.phase_deg == 0, "independent per-channel scaling");
        } else {
            check(!b.coherence && !b.phase_deg, "unresolved channel");
        }
    }

    Coherence quiet(16, 16, 1, 1);
    for (int i = 0; i < 2; ++i) quiet.update(Spectrum(9, 1e-120), Spectrum(9, {0, 1e-120}));
    near(quiet.at(1).coherence.value(), 1, "avoid density-product underflow");
    check(quiet.at(1).phase_deg == 90, "tiny signal phase");
    Coherence silent(16, 16, 1, 1);
    for (int i = 0; i < 2; ++i) silent.update(Spectrum(9), Spectrum(9, 1));
    check(!silent.at(1).coherence && !silent.at(1).phase_deg &&
          silent.at(1).right_psd > 0, "one channel silent");
}

void check_reference() {
    using Complex = std::complex<long double>;
    std::mt19937 rng(913);
    std::uniform_int_distribution<int> count(-16, 16);
    const auto random_value = [&] { return count(rng) / 32.0; };
    Coherence c(64, 44100, 0, 32);
    std::vector<long double> left(33), right(33);
    std::vector<Complex> cross(33);
    for (unsigned frame = 0; frame < 53; ++frame) {
        Spectrum l(33), r(33);
        for (unsigned k = 0; k <= 32; ++k) {
            const bool real = !k || k == 32;
            l[k] = {random_value(), real ? 0 : random_value()};
            r[k] = {random_value(), real ? 0 : random_value()};
            const Complex x(l[k]), y(r[k]);
            left[k] += std::norm(x);
            right[k] += std::norm(y);
            cross[k] += std::conj(x) * y;
        }
        c.update(l, r);
    }
    for (unsigned k = 0; k <= 32; ++k) {
        const auto b = c.at(k);
        const long double scale = (!k || k == 32 ? 2 : 1) * 64.0L / (53 * 3 * 44100);
        near(b.left_psd, static_cast<double>(left[k] * scale), "reference left");
        near(b.right_psd, static_cast<double>(right[k] * scale), "reference right");
        near(b.cross_real, static_cast<double>(cross[k].real() * scale), "reference real");
        near(b.cross_imag, static_cast<double>(cross[k].imag() * scale), "reference imag");
        const auto ratio = std::norm(cross[k]) / (left[k] * right[k]);
        near(b.coherence.value(), static_cast<double>(ratio), "reference squared coherence");
        const auto angle = std::arg(cross[k]) * 180 / std::acos(-1.0L);
        near(b.phase_deg.value(), static_cast<double>(angle), "reference principal phase");
    }
}

template<class Error, class Function>
void rejects(Function fn) {
    try {
        fn();
    } catch (const Error&) {
        return;
    }
    throw std::runtime_error("invalid coherence argument accepted");
}

void check_validation() {
    for (unsigned n : {0u, 8u, 17u, 131072u}) {
        rejects<std::invalid_argument>([&] { Coherence invalid(n, 44100, 0, 1); });
    }
    rejects<std::invalid_argument>([] { Coherence invalid(16, 0, 0, 1); });
    rejects<std::invalid_argument>([] { Coherence invalid(16, 100, 4, 3); });
    rejects<std::invalid_argument>([] { Coherence invalid(16, 100, 1, 9); });
    Coherence c(16, 16000, 2, 4);
    rejects<std::logic_error>([&] { c.at(2); });
    rejects<std::out_of_range>([&] { c.at(1); });
    rejects<std::out_of_range>([&] { c.at(5); });
    Spectrum x(9, 0.25), bad(9, 1);
    rejects<std::invalid_argument>([&] { c.update(Spectrum(8), x); });
    rejects<std::invalid_argument>([&] { c.update(x, Spectrum(10)); });
    c.update(x, x);
    bad[8] = {0, std::numeric_limits<double>::quiet_NaN()};
    rejects<std::invalid_argument>([&] { c.update(x, bad); });
    bad[8] = 0;
    bad[4] = std::numeric_limits<double>::infinity();
    rejects<std::invalid_argument>([&] { c.update(bad, x); });
    check(c.frames() == 1 && c.at(2).phase_deg == 0, "invalid frame changed state");
    near(c.at(2).left_psd, 0.0625 / 3000, "failed update changed sums");
}

}  // namespace

int main() {
    try {
        check_scale_and_phase();
        check_cancellation();
        check_resolution();
        check_reference();
        check_validation();
        std::cout << "Coherence tests passed (53 reference frames, 33 bins)\n";
    } catch (const std::exception& error) {
        std::cerr << "Coherence test failed: " << error.what() << '\n';
        return 1;
    }
}
