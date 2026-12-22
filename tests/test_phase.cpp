#include "phase.hpp"

#include <algorithm>
#include <cmath>
#include <iostream>
#include <limits>
#include <stdexcept>

namespace {

using sweepglass::PhaseMeter;
using Spectrum = std::vector<std::complex<double>>;
const double pi = std::acos(-1.0);
const long double turn = 2 * std::acos(-1.0L);

void check(bool pass, const char* message) {
    if (!pass) throw std::runtime_error(message);
}

void near(double actual, double expected, double tolerance, const char* message) {
    check(std::abs(actual - expected) <= tolerance, message);
}

template<class Function>
void rejects(Function fn) {
    try {
        fn();
    } catch (const std::invalid_argument&) {
        return;
    }
    throw std::runtime_error("invalid phase measurement accepted");
}

void check_precision() {
    double worst = 0;
    unsigned count = 0;
    for (unsigned n = 16; n <= 65536; n *= 2) {
        for (unsigned hop : {1u, n / 4, n - 1, n}) {
            constexpr unsigned rate = 48000;
            const double spacing = static_cast<double>(rate) / n;
            PhaseMeter meter(n, hop, rate);
            Spectrum bins(n / 2 + 1);
            for (double offset : {-0.37, 0.0, 0.24}) {
                // Form the entire continuous phase advance of a sinusoid
                // independently, including many thousands of complete turns.
                for (unsigned k : {1u, n / 4, n / 2 - 1}) bins[k] = std::polar(0.5, 2.93);
                meter.update(bins);
                for (unsigned k : {1u, n / 4, n / 2 - 1}) {
                    const long double phase = 2.93L + turn * (k + static_cast<long double>(offset)) * hop / n;
                    bins[k] = {static_cast<double>(std::cos(phase)), static_cast<double>(std::sin(phase))};
                }
                const auto& result = meter.update(bins);
                for (unsigned k : {1u, n / 4, n / 2 - 1}) {
                    const double hz = result[k].instant_hz.value();
                    const double error = std::abs(hz / spacing - (k + offset));
                    check(error < 1e-10, "known frequency offset");
                    worst = std::max(worst, error);
                    ++count;
                }
            }
        }
    }
    std::cout << "Phase advances: " << count << " cases, max error " << worst << " bins\n";
}

void check_steps() {
    PhaseMeter meter(32, 32, 32000);
    Spectrum bins(17);
    bins[0] = {-1, -0.0};
    bins[16] = {-1, 0.0};
    double phase = 2.9;
    bins[6] = std::polar(0.25, phase);
    const auto& first = meter.update(bins);
    check(first.size() == 17 && first[0].phase_rad == pi && first[16].phase_rad == pi,
          "negative real principal phase");
    check(!first[6].instant_hz && !first[0].instant_hz && !first[16].instant_hz,
          "first frame frequency");
    const auto* storage = first.data();
    for (double step : {0.21, -0.39, 0.0, 0.45, -0.32, 0.17}) {
        phase += 2 * pi * step;
        bins[6] = std::polar(1.0, phase);
        const auto& data = meter.update(bins);
        check(data.data() == storage, "output storage replaced");
        near(data[6].instant_hz.value(), (6 + step) * 1000, 3e-12, "frequency step");
        near(data[6].phase_rad.value(), std::remainder(phase, 2 * pi), 2e-15, "principal phase");
        check(!data[0].instant_hz && !data[16].instant_hz, "endpoint frequency");
    }
}

void check_resolution() {
    constexpr double threshold = 256 * std::numeric_limits<double>::epsilon();
    PhaseMeter meter(16, 16, 16000);
    Spectrum input(9);
    input[8] = 1;  // Even the last bin sets the reference for every other bin.
    input[1] = std::nextafter(threshold, 0.0);
    input[2] = threshold;
    input[3] = std::nextafter(threshold, 1.0);
    input[4] = {0.0, -0.75};
    meter.update(input);
    const auto& result = meter.update(input);
    check(!result[1].phase_rad && !result[2].phase_rad && !result[2].instant_hz,
          "resolution floor must be inclusive");
    check(result[3].phase_rad == 0 && result[3].instant_hz == 3000, "above resolution floor");
    check(result[4].phase_rad == -pi / 2 && result[4].instant_hz == 4000, "quadrature");
    input[3] = 0;
    const auto& interrupted = meter.update(input);
    check(!interrupted[3].phase_rad && !interrupted[3].instant_hz, "unresolved phase cleared");
    input[3] = -1;
    const auto& restored = meter.update(input);
    check(restored[3].phase_rad == pi && !restored[3].instant_hz &&
          restored[4].instant_hz == 4000, "per-bin continuity");
    check(meter.update(input)[3].instant_hz == 3000, "recovered after one hop");

    const auto& silence = meter.update(Spectrum(9));
    for (const auto& b : silence) check(!b.phase_rad && !b.instant_hz, "silence");
    Spectrum quiet(9);
    quiet[4] = {0, 1e-280};
    const auto& tiny = meter.update(quiet);
    check(tiny[4].phase_rad == pi / 2 && !tiny[4].instant_hz, "tiny frame after silence");
    check(meter.update(quiet)[4].instant_hz == 4000, "tiny resolved pair");
}

void check_boundaries() {
    PhaseMeter meter(16, 1, 16001);
    Spectrum x(9, 1);
    meter.update(x);
    x[1] = 1;
    x[7] = -1;
    x[4] = {0, -1};  // Expected pi/2, observed -pi/2.
    const auto& limits = meter.update(x);
    check(limits[1].instant_hz == 0 && limits[7].instant_hz == 8000.5, "inclusive Hz limits");
    check(!limits[4].instant_hz && limits[4].phase_rad == -pi / 2, "half-turn ambiguity");
    x[1] = std::polar(1., -0.01);
    x[7] = std::polar(1., 0.01);
    const auto& outside = meter.update(x);
    check(!outside[1].instant_hz && !outside[7].instant_hz, "out-of-range frequency");
    check(outside[4].instant_hz == 0, "ambiguous advance preserves current phase");

    for (double sign : {-1.0, 1.0}) {
        for (double distance : {0.0, 0.5e-12, 2e-12}) {
            PhaseMeter test(16, 16, 16000);
            Spectrum edge(9);
            edge[3] = 1;
            test.update(edge);
            edge[3] = std::polar(1., sign * (pi - distance));
            const auto& b = test.update(edge)[3];
            check(b.phase_rad.has_value(), "half-turn still has phase");
            if (distance < 1e-12) {
                check(!b.instant_hz, "ambiguous half-turn accepted");
            } else {
                near(b.instant_hz.value(), 3000 + 500 * sign, 1e-9, "half-turn margin sign");
            }
        }
    }
}

void check_validation() {
    for (unsigned n : {0u, 8u, 31u, 131072u}) {
        rejects([&] { PhaseMeter invalid(n, 1, 8000); });
    }
    rejects([] { PhaseMeter invalid(16, 0, 8000); });
    rejects([] { PhaseMeter invalid(16, 17, 8000); });
    rejects([] { PhaseMeter invalid(16, 4, 0); });

    PhaseMeter meter(16, 16, 16000);
    Spectrum bins(9);
    bins[2] = 1;
    meter.update(bins);
    bins[2] = {0, 1};
    const auto& before = meter.update(bins);
    check(before[2].instant_hz == 2250, "atomicity fixture");
    rejects([&] { meter.update(Spectrum(8)); });
    rejects([&] { meter.update(Spectrum(10)); });
    for (double bad : {std::numeric_limits<double>::quiet_NaN(),
                       std::numeric_limits<double>::infinity()}) {
        Spectrum invalid(9, -1);
        invalid.back() = {0, bad};
        rejects([&] { meter.update(invalid); });
        invalid.back() = {bad, 0};
        rejects([&] { meter.update(invalid); });
    }
    check(before[2].phase_rad == pi / 2 && before[2].instant_hz == 2250,
          "invalid frame changed published output");
    bins[2] = 1;
    check(meter.update(bins)[2].instant_hz == 1750, "invalid frame changed phase history");
}

}  // namespace

int main() {
    try {
        check_precision();
        check_steps();
        check_resolution();
        check_boundaries();
        check_validation();
        std::cout << "Phase tests passed\n";
    } catch (const std::exception& error) {
        std::cerr << "Phase test failed: " << error.what() << '\n';
        return 1;
    }
}
