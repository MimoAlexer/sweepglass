#include "mel.hpp"

#include <algorithm>
#include <cmath>
#include <iostream>
#include <limits>
#include <stdexcept>

namespace {
using sweepglass::MelBank;
using Amplitudes = std::vector<double>;

void check(bool pass, const char* what) {
    if (!pass) throw std::runtime_error(what);
}

template<class Fn> void reject(Fn op) {
    try { op(); } catch (const std::invalid_argument&) { return; }
    throw std::runtime_error("invalid Mel input accepted");
}

void vertex() {
    // 700 Hz bins and three equal log intervals yield vertices at exactly
    // 0, 700, 2100, 4900 Hz. The end bins and the unselected bin are silent.
    MelBank bank(16, 11200, 0, 7, 16, 2);
    const auto& f = bank.filters();
    check(f.size() == 2 && f[0].center_hz == 700 && f[1].center_hz == 2100
          && f[0].bins == 2 && f[1].bins == 5, "triangle vertex or support");
    Amplitudes a(9);
    a[0] = a[7] = a[8] = 1.;
    const auto& p = bank.analyze(a);
    check(p[0] == 0 && p[1] == 0, "crop endpoints must have zero weight");
    a[1] = 1;
    bank.analyze(a);
    check(p[0] == 1.L / 3 && p[1] == 0, "center must touch only one triangle");
    a[1] = 0;
    a[2] = 1;
    bank.analyze(a);
    check(p[0] == 1.L / 6 && p[1] == 1.L / 6, "linear overlap in hertz");
    std::fill(a.begin(), a.end(), 1.);
    bank.analyze(a);
    check(p[0] == .5L && p[1] == 1.L, "unexpected area normalization");
    MelBank padded(32, 22400, 0, 7, 16, 2);
    const auto& q = padded.analyze(Amplitudes(17, 1.));
    check(q[0] == .25L && q[1] == .5L, "padding must reduce power per bin");
}

void dense(unsigned fft, unsigned rate, unsigned first, unsigned last, unsigned window, unsigned bands) {
    MelBank bank(fft, rate, first, last, window, bands);
    const auto& filters = bank.filters();
    check(filters.size() == bands, "filter count");
    const long double step = static_cast<long double>(rate) / fft;
    const long double lower = step * first, upper = step * last;
    check(filters.front().lower_hz == lower && filters.back().upper_hz == upper, "exact outer edges");
    // Derive the geometric grid from the ratio (upper + 700)/(lower + 700),
    // independent of the log-coordinate interpolation in the implementation.
    const long double span = std::log1p((upper - lower) / (lower + 700));
    const auto edge = [&](unsigned i) {
        return lower + (lower + 700) * std::expm1(span * i / (bands + 1));
    };
    Amplitudes a(fft / 2 + 1);
    for (unsigned k = 0; k < a.size(); ++k) a[k] = ((k * 7919 + 13) % 4096) / 4096.;
    const auto& p = bank.analyze(a);
    const auto* storage = p.data();
    check(p.size() == bands, "power vector length");
    unsigned memberships = 0;
    const auto m = window ? window : fft;
    for (unsigned i = 0; i < bands; ++i) {
        const auto f = filters[i];
        check(f.lower_hz < f.center_hz && f.center_hz < f.upper_hz, "positive width");
        if (i) check(filters[i - 1].center_hz == f.lower_hz && filters[i - 1].upper_hz == f.center_hz,
                     "neighbor overlap");
        check(std::abs(f.lower_hz - edge(i)) <= 5e-15L * edge(i)
              && std::abs(f.center_hz - edge(i + 1)) <= 5e-15L * edge(i + 1)
              && std::abs(f.upper_hz - edge(i + 2)) <= 5e-15L * edge(i + 2), "Mel frequency grid");

        // Evaluate each full triangle independently against every bin.
        unsigned bins = 0;
        long double expected = 0;
        const long double lo = f.lower_hz, mid = f.center_hz, hi = f.upper_hz;
        for (unsigned k = first; k <= last; ++k) {
            const auto hz = k * step;
            const auto weight = std::min((hz - lo) / (mid - lo), (hi - hz) / (hi - mid));
            if (weight <= 0) continue;
            ++bins;
            const auto scale = (k == 0 || k == fft / 2 ? 2.L : 1.L) * m / (3.L * fft);
            expected += weight * a[k] * a[k] * scale;
        }
        check(f.bins == bins, "positive-weight count");
        check(std::abs(p[i] - expected) <= 3e-13L * expected, "dense triangle power");
        memberships += bins;
    }
    check(memberships <= 2 * (last - first - 1), "more than two filters per bin");
    std::fill(a.begin(), a.end(), 0.);
    check(storage == bank.analyze(a).data(), "scratch buffer changed");
    check(std::all_of(p.begin(), p.end(), [](long double x) { return x == 0; }), "stale power");
}

void invalid() {
    reject([] { MelBank bad(15, 8000, 0, 7, 0, 1); });
    reject([] { MelBank bad(16, 8000, 0, 7, 32, 1); });
    reject([] { MelBank bad(16, 0, 0, 7, 0, 1); });
    reject([] { MelBank bad(16, 8000, 2, 2, 0, 1); });
    reject([] { MelBank bad(16, 8000, 3, 2, 0, 1); });
    reject([] { MelBank bad(16, 8000, 1, 9, 0, 1); });
    reject([] { MelBank bad(16, 8000, 0, 7, 0, 0); });
    reject([] { MelBank bad(16, 8000, 0, 7, 0, 257); });
    MelBank bank(16, 8000, 1, 7, 16, 4);
    Amplitudes a(9, .5);
    const auto& active = bank.analyze(a);
    const auto before = active;
    reject([&] { bank.analyze(Amplitudes(8)); });
    reject([&] { bank.analyze(Amplitudes(10)); });
    for (double bad : {-1., std::numeric_limits<double>::infinity(), std::numeric_limits<double>::quiet_NaN()}) {
        for (unsigned k : {1u, 4u, 7u}) {
            a[k] = bad;
            reject([&] { bank.analyze(a); });
            a[k] = .5;
        }
    }
    check(before == active, "invalid frame changed prior results");
}
}  // namespace

int main() {
    vertex();
    dense(16, 8000, 5, 6, 16, 256);
    dense(16, 8000, 0, 8, 0, 1);
    dense(128, 11025, 7, 50, 16, 64);
    dense(512, 16000, 0, 256, 512, 40);
    dense(4096, 44100, 11, 2048, 256, 256);
    dense(65536, 1, 0, 32768, 16, 9);
    dense(65536, 48000, 305, 32768, 65536, 1);
    dense(65536, std::numeric_limits<unsigned>::max(), 32620, 32768, 1024, 256);
    invalid();
    std::cout << "Mel filterbank tests passed\n";
}
