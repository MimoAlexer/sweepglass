#include "chroma.hpp"

#include <algorithm>
#include <cmath>
#include <iostream>
#include <limits>
#include <numeric>
#include <stdexcept>

namespace {
using sweepglass::Chroma;
using Classes = std::array<long double, 12>;

void check(bool ok, const char* what) {
    if (!ok) throw std::runtime_error(what);
}

template<class Fn> void reject(Fn operation) {
    try { operation(); } catch (const std::invalid_argument&) { return; }
    throw std::runtime_error("invalid chroma operation accepted");
}

void reference(unsigned fft, unsigned rate, unsigned first, unsigned last,
               unsigned window, double a4) {
    Chroma bank(fft, rate, first, last, window, a4);
    std::vector<double> amplitude(fft / 2 + 1);
    for (unsigned k = 0; k <= fft / 2; ++k) {
        amplitude[k] = (1 + (k * 373) % 1009) / 1024.0;
    }
    // Direct MIDI coordinates including negative notes and every octave.
    // Interpolate from the lower semitone and normalize before summing.
    Classes expected{};
    long double total = 0;
    for (unsigned k = std::max(first, 1u); k <= last; ++k) {
        const long double hz = static_cast<long double>(k) * rate / fft;
        const auto pitch = 69 + 12 * (std::log2(hz) - std::log2(static_cast<long double>(a4)));
        const int note = static_cast<int>(std::floor(pitch));
        const auto lower = static_cast<unsigned>((note % 12 + 12) % 12);
        const long double fraction = pitch - note;
        const long double x = amplitude[k];
        const auto power = x * x * (k == fft / 2 ? 2 : 1) * (window ? window : fft) / (3 * fft);
        expected[lower] += (1 - fraction) * power;
        expected[(lower + 1) % 12] += fraction * power;
        total += power;
    }
    const auto actual = bank.analyze(amplitude);
    const long double tolerance = 5e-14L + 65536 * std::numeric_limits<long double>::epsilon();
    for (unsigned j = 0; j < 12; ++j) {
        check(actual[j] >= 0 && std::abs(actual[j] - expected[j]) <= tolerance * total,
              "direct pitch-class interpolation");
    }
    const auto sum = std::accumulate(actual.begin(), actual.end(), 0.0L);
    check(std::abs(sum - total) <= 3e-14L * total, "positive-bin power conservation");
    std::fill(amplitude.begin(), amplitude.end(), 0);
    check(bank.analyze(amplitude) == Classes{}, "silence after a nonzero frame");
}

void directed() {
    std::vector<double> x(17);
    x[0] = 1;
    const Chroma all(32, 3520, 0, 16, 0, 440);
    check(all.analyze(x) == Classes{}, "DC excluded");
    check(Chroma(32, 3520, 0, 0, 32, 440).analyze(x) == Classes{}, "DC-only selection");
    for (unsigned k : {1u, 2u, 4u, 8u, 16u}) x[k] = .5;
    Classes expected{};
    expected[9] = .5L;  // Four interior bins plus Nyquist with twice the weight.
    check(all.analyze(x) == expected, "octave folding and Nyquist");
    expected[9] = 1.0L / 12;
    check(Chroma(32, 3520, 16, 16, 16, 440).analyze(x) == expected, "padded Nyquist only");
    check(Chroma(32, 3520, 2, 2, 32, 440).analyze(x) == expected, "interior only");

    // Fix a single bin at 440 Hz and tune all 12 intervals, including B to C.
    for (unsigned j = 0; j < 12; ++j) {
        for (double fraction : {0., .25, .5, .75}) {
            const double a4 = 440 * std::exp2((9.0 - j - fraction) / 12);
            const auto actual = Chroma(32, 3520, 4, 4, 32, a4).analyze(x);
            Classes split{};
            split[j] = 1 - fraction;
            split[(j + 1) % 12] = fraction;
            for (unsigned i = 0; i < 12; ++i) {
                check(std::abs(12 * actual[i] - split[i]) < 3e-14L, "semitone split");
            }
        }
    }

    // A4 and the bin center differ by 1074 octaves. Dividing directly
    // would overflow binary64. The pitch class is still exactly A.
    x[1] = .75;
    expected[9] = .1875L;
    const auto tiny = std::numeric_limits<double>::denorm_min();
    check(Chroma(32, 32, 1, 1, 32, tiny).analyze(x) == expected, "subnormal A4");
    check(Chroma(32, 32, 1, 1, 32, 0x1p1023).analyze(x) == expected, "very high A4");
}

void invalid() {
    reject([] { Chroma(8, 1, 0, 1, 0, 440); });
    reject([] { Chroma(24, 1, 0, 1, 16, 440); });
    reject([] { Chroma(32, 1, 0, 1, 23, 440); });
    reject([] { Chroma(32, 1, 0, 1, 64, 440); });
    reject([] { Chroma(32, 0, 0, 1, 16, 440); });
    reject([] { Chroma(32, 1, 2, 1, 16, 440); });
    reject([] { Chroma(32, 1, 0, 17, 16, 440); });
    reject([] { Chroma(32, 1, 0, 1, 16, 0); });
    const Chroma bank(16, 8000, 1, 8, 16, 440);
    reject([&] { bank.analyze(std::vector<double>(8)); });
    reject([&] { bank.analyze(std::vector<double>(10)); });
    for (double bad : {-1., std::numeric_limits<double>::infinity(),
                       std::numeric_limits<double>::quiet_NaN()}) {
        reject([&] { Chroma(16, 8000, 1, 8, 16, bad); });
        std::vector<double> x(9);
        x[8] = bad;
        reject([&] { bank.analyze(x); });
    }
}
}  // namespace

int main() {
    directed();
    invalid();
    reference(16, 1, 0, 8, 0, 440);
    reference(128, 44100, 0, 64, 32, 432);
    reference(1024, 48000, 7, 389, 256, 442.5);
    reference(65536, 1, 1, 33, 16, std::numeric_limits<double>::max());
    reference(65536, std::numeric_limits<unsigned>::max(), 0, 32768, 1024,
              std::numeric_limits<double>::denorm_min());
    std::cout << "Chroma interpolation and conservation tests passed\n";
}
