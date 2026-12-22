#include "refine.hpp"

#include <algorithm>
#include <cmath>
#include <iostream>
#include <limits>
#include <stdexcept>
#include <vector>

namespace {
using sweepglass::HannEstimator;
struct Grid { unsigned fft, window; };
constexpr double amplitude = .625;

void check(bool ok, const char* what) {
    if (!ok) throw std::runtime_error(what);
}

// Independent long-double Fourier projections. The analytic case isolates
// one lobe. The real sinusoid includes the negative-frequency image.
std::vector<double> project(Grid g, unsigned k, double offset, bool real, double phase = 0) {
    const long double turn = 2 * std::acos(-1.0L);
    const auto s = static_cast<unsigned>(std::round(static_cast<double>(g.fft) / g.window));
    std::vector<double> bins(g.fft / 2 + 1);
    for (unsigned j : {k - s, k - 1, k, k + 1, k + s}) {
        long double re = 0, im = 0;
        for (unsigned i = 0; i < g.window; ++i) {
            const auto w = (1 - std::cos(turn * i / g.window)) / g.window;
            const auto t = turn * i / g.fft;
            if (real) {
                const auto x = 2 * amplitude * std::cos((k + static_cast<long double>(offset)) * t + phase);
                re += w * x * std::cos(j * t);
                im -= w * x * std::sin(j * t);
            } else {
                const auto angle = (static_cast<long double>(k) - j + offset) * t;
                re += w * amplitude * std::cos(angle);
                im += w * amplitude * std::sin(angle);
            }
        }
        bins[j] = static_cast<double>(std::hypot(re, im));
    }
    return bins;
}

void analytic() {
    double error = 0, gain = 0;
    unsigned count = 0;
    for (Grid g : {Grid{32, 18}, {32, 22}, {32, 30}, {64, 42}, {64, 44}, {256, 48},
                   {512, 400}, {512, 480}, {2048, 1102}, {4096, 4094}, {65536, 126},
                   {65536, 18}, {128, 64}, {512, 512}}) {
        const HannEstimator estimator(g.fft, g.window);
        const auto k = g.fft / 4;
        const double spacing = static_cast<double>(g.fft) / g.window;
        // The latter two locations put one side exactly one natural bin
        // away from the source, at the removable zero in the Hann response.
        const auto shift = spacing - std::round(spacing);
        for (double offset : {-.5, -.499, -.31, -1e-10, 0., 1e-12, .13, .499, .5, -shift, shift}) {
            const auto fit = estimator.estimate(project(g, k, offset, false), k);
            check(fit.has_value(), "rejected isolated analytic lobe");
            error = std::max(error, std::abs(fit->offset - offset));
            gain = std::max(gain, std::abs(fit->amplitude / amplitude - 1));
            ++count;
        }
    }
    std::cout << count << " analytic lobes, max bin error " << error
              << ", relative amplitude error " << gain << std::endl;
    check(error < 5e-12 && gain < 3e-14, "analytic Hann accuracy");
}

void real_tones() {
    double error = 0, gain = 0;
    unsigned count = 0;
    for (Grid g : {Grid{32, 18}, {64, 42}, {256, 48}, {512, 400}, {512, 480},
                   {2048, 1102}, {65536, 18}, {65536, 126}}) {
        const HannEstimator estimator(g.fft, g.window);
        std::vector<unsigned> centers{g.fft / 4};
        if (g.window >= 400) {
            const auto guard = static_cast<unsigned>(std::ceil(3.0 * g.fft / g.window));
            centers.push_back(guard);
            centers.push_back(g.fft / 2 - guard);
        }
        for (const auto k : centers) {
            for (double offset : {-.45, -.13, 0., .28, .45}) {
                for (double phase : {0., .59, 1.37}) {
                    const auto fit = estimator.estimate(project(g, k, offset, true, phase), k);
                    check(fit.has_value(), "rejected isolated real tone");
                    error = std::max(error, std::abs(fit->offset - offset));
                    gain = std::max(gain, std::abs(fit->amplitude / amplitude - 1));
                    ++count;
                }
            }
        }
    }
    std::cout << count << " real tones, max bin error " << error
              << ", relative amplitude error " << gain << std::endl;
    check(error < .004 && gain < .002, "real Hann accuracy");
}

void gates() {
    for (unsigned bad : {1u, 14u, 17u, 399u, 511u, 514u}) {
        try {
            HannEstimator invalid(512, bad);
            throw std::runtime_error("invalid window accepted");
        } catch (const std::invalid_argument&) {}
    }
    constexpr Grid g{2048, 1102};
    constexpr unsigned k = 280;
    const HannEstimator estimator(g.fft, g.window);
    for (unsigned bin : {5u, 6u, 1018u, 1019u}) {
        const auto fit = estimator.estimate(project(g, bin, .13, false), bin);
        check(fit.has_value() == (bin == 6 || bin == 1018), "natural-bin edge guard");
    }
    auto bins = project(g, k, 0, false);
    for (unsigned j : {k - 2, k - 1, k + 1, k + 2}) {
        const auto saved = bins[j];
        for (double bad : {1., -1., std::numeric_limits<double>::quiet_NaN()}) {
            bins[j] = bad;
            check(!estimator.estimate(bins, k), "bad neighbor or nonmaximum");
        }
        bins[j] = saved;
    }
    bins[k - 2] *= .8;
    bins[k + 2] *= .8;
    check(!estimator.estimate(bins, k), "shape gate with unchanged imbalance");
    bins[k - 2] = bins[k + 2] = 0;
    check(!estimator.estimate(bins, k), "zero side sum");
    check(!estimator.estimate({}, k), "wrong vector size");
    for (double offset : {-.503, -.502, -.501, .501, .502, .503}) {
        auto side = project(g, k, offset, false);
        side[k - 1] = side[k + 1] = side[k] * .999;
        const auto fit = estimator.estimate(side, k);
        if (std::abs(offset) > .502) check(!fit, "excess offset");
        else check(fit && fit->offset == std::copysign(.5, offset), "half-bin clamp");
    }
    // A real tone's mirror can shift the displayed peak at extreme padding.
    constexpr Grid dense{65536, 18};
    constexpr unsigned edge = 10923;
    const auto slope = project(dense, edge, 0, true);
    check(slope[edge] < std::max(slope[edge - 1], slope[edge + 1]), "mirror fixture");
    check(!HannEstimator(dense.fft, dense.window).estimate(slope, edge), "mirror slope accepted");
}
}  // namespace

int main() {
    analytic();
    real_tones();
    gates();
    std::cout << "Even-window refinement tests passed\n";
}
