#include "peak_filter.hpp"

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <iostream>
#include <limits>
#include <random>
#include <stdexcept>

namespace {

using sweepglass::Peak;
using sweepglass::PeakFilter;
using Peaks = std::vector<Peak>;
using Values = std::vector<double>;

void check(bool pass, const char* message) {
    if (!pass) throw std::runtime_error(message);
}

void same(const Peaks& actual, const Peaks& expected) {
    check(actual.size() == expected.size(), "accepted peak count");
    for (std::size_t i = 0; i < actual.size(); ++i) {
        check(actual[i].bin == expected[i].bin && actual[i].amplitude == expected[i].amplitude,
              "rank or measured amplitude changed");
    }
}

// Independent oracle for exact-valued fixtures. Walk both sides to a
// strictly higher sample, crossing equal plateaus and separated equal peaks.
double direct(const Values& a, std::size_t k) {
    double l = a[k], r = a[k];
    for (auto i = k; i && a[i - 1] <= a[k]; --i) l = std::min(l, a[i - 1]);
    for (auto i = k + 1; i < a.size() && a[i] <= a[k]; ++i) r = std::min(r, a[i]);
    const double base = k == 0 ? r : (k + 1 == a.size() ? l : std::max(l, r));
    if (!a[k]) return 0;
    if (!base) return std::numeric_limits<double>::infinity();
    return 20 * std::log10(a[k] / base);
}

Peaks oracle(const Values& a, const Peaks& ranked, unsigned rate, double threshold,
             double spacing, std::size_t limit) {
    Peaks result;
    for (const auto& peak : ranked) {
        if (result.size() == limit) break;
        if (direct(a, peak.bin) < threshold) continue;
        bool allowed = true;
        for (const auto& accepted : result) {
            const std::uint64_t delta = std::max(peak.bin, accepted.bin) -
                                        std::min(peak.bin, accepted.bin);
            if (delta * rate < static_cast<long double>(spacing) * (2 * (a.size() - 1))) {
                allowed = false;
            }
        }
        if (allowed) result.push_back(peak);
    }
    return result;
}

void check_random() {
    constexpr unsigned n = 256;
    std::mt19937 rng(912);
    std::uniform_int_distribution<unsigned> amplitude(0, 10);
    for (unsigned run = 0; run < 768; ++run) {
        const unsigned rate = run % 2 ? 44100 : std::numeric_limits<unsigned>::max();
        const double spacing = (run % 29) * static_cast<double>(rate) / n;
        const double threshold = (run % 17) * 0.5;
        const unsigned limit = run % 31;
        PeakFilter filter(n, rate, threshold, spacing);
        for (unsigned sample = 0; sample < 2; ++sample) {
            Values a(n / 2 + 1);
            for (double& x : a) x = amplitude(rng) / 16.0;
            // Include only the strongest bin on each plateau, cropping and
            // applying a floor to the ranked input before the reference pass.
            Peaks ranked;
            for (std::size_t k = 0; k < a.size();) {
                auto last = k;
                while (last + 1 < a.size() && a[last + 1] == a[k]) ++last;
                const auto bin = k && last + 1 == a.size() ? last : k;
                if (a[k] > 0.125 && (!k || a[k - 1] < a[k]) &&
                    (last + 1 == a.size() || a[last + 1] < a[k]) &&
                    bin >= run % 9 && bin <= n / 2 - run % 13) {
                    ranked.push_back({bin, a[bin]});
                }
                k = last + 1;
            }
            std::stable_sort(ranked.begin(), ranked.end(), [](const Peak& x, const Peak& y) {
                return x.amplitude > y.amplitude;
            });
            same(filter.apply(a, ranked, limit), oracle(a, ranked, rate, threshold, spacing, limit));
            for (std::size_t k = 0; k < a.size(); ++k) {
                check(filter.prominence_db(k) == direct(a, k), "full-grid prominence oracle");
            }
        }
    }
}

void check_edges() {
    constexpr double epsilon = std::numeric_limits<double>::epsilon();
    const double edge = 1 - 64 * epsilon;
    const Values plateau{edge, 1, 1, 0.25, 0.5, 0.25, 1, 1, edge};
    const Peaks ranked{{0, edge}, {8, edge}, {4, 0.5}};
    const double high = 20 * std::log10(4.0);
    PeakFilter exact(16, 16000, high, 0);
    same(exact.apply(plateau, ranked, 3), {{0, edge}, {8, edge}});
    check(exact.prominence_db(0) == high && exact.prominence_db(8) == high,
          "one-sided edge plateau at tolerance");
    Values outside = plateau;
    outside[0] = outside[8] = 1 - 65 * epsilon;
    exact.apply(outside, {}, 0);
    check(exact.prominence_db(0) == 0 && exact.prominence_db(8) == 0, "outside edge tolerance");
    Values interior{0.25, 1, edge, 0.25, 0.25, 0.25, 0.25, 0.25, 0.25};
    exact.apply(interior, {}, 0);
    check(exact.prominence_db(2) == 0, "interior neighbor was snapped");

    Values equal{0.25, 1, 0.5, 1, 0.25, 1, 0.5, 0.75, 0.25};
    const Peaks peaks{{1, 1}, {3, 1}, {5, 1}, {7, 0.75}};
    same(exact.apply(equal, peaks, 8), {{1, 1}, {3, 1}, {5, 1}});
    PeakFilter above(16, 16000, std::nextafter(high, 240.0), 0);
    check(above.apply(equal, peaks, 8).empty(), "threshold one ulp above prominence");
    PeakFilter zero(16, 16000, 0, 0);
    same(zero.apply(Values(9, 1), {{0, 1}}, 1), {{0, 1}});
    check(zero.prominence_db(0) == 0, "constant positive plateau");
    PeakFilter maximum(16, 16000, 240, 0);
    equal[0] = equal[8] = 0;
    same(maximum.apply(equal, peaks, 8), {{1, 1}, {3, 1}, {5, 1}});
    check(std::isinf(maximum.prominence_db(3)) && maximum.prominence_db(0) == 0,
          "zero floor and zero sample");
    equal[0] = equal[8] = std::numeric_limits<double>::denorm_min();
    maximum.apply(equal, peaks, 8);
    check(std::isfinite(maximum.prominence_db(3)) && maximum.prominence_db(3) > 6000,
          "finite subnormal floor");
}

void check_spacing() {
    // A stronger peak outside the crop limits bin 3's prominence. Once
    // rejected, bin 3 must not exclude bin 5, and top=2 must reach bin 8.
    const Values x{0, 1, 0.75, 0.875, 0.01, 0.75, 0.01, 0.02, 0.5};
    const Peaks ranked{{3, 0.875}, {5, 0.75}, {8, 0.5}};
    PeakFilter filter(16, 16000, 15, 3000);
    same(filter.apply(x, ranked, 2), {{5, 0.75}, {8, 0.5}});
    check(filter.prominence_db(3) == direct(x, 3), "cropped higher neighbor");
    const Values y{0.5, 0, 0.75, 0, 1, 0, 0.75, 0, 0.5};
    const Peaks order{{4, 1}, {2, 0.75}, {6, 0.75}, {0, 0.5}, {8, 0.5}};
    constexpr double gap = 5512.5;  // Two bins at 44100/16 Hz.
    PeakFilter exact(16, 44100, std::nullopt, gap);
    same(exact.apply(y, order, 5), order);
    check(std::isinf(exact.prominence_db(4)), "spacing-only prominence query");
    PeakFilter above(16, 44100, std::nullopt, std::nextafter(gap, 22050.0));
    same(above.apply(y, order, 5), {{4, 1}, {0, 0.5}, {8, 0.5}});
    PeakFilter all(16, 44101, std::nullopt, 22050.5);
    same(all.apply(y, order, 5), {{4, 1}});
    same(all.apply(y, {{0, 0.5}, {8, 0.5}}, 2), {{0, 0.5}, {8, 0.5}});
    check(all.apply(y, order, 0).empty(), "zero limit");
}

void check_dense() {
    constexpr unsigned n = 65536;
    Values amplitudes(n / 2 + 1, 0.25);
    Peaks ranked;
    for (unsigned k = 0; k <= n / 2; k += 2) {
        amplitudes[k] = 1;
        ranked.push_back({k, 1});
    }
    PeakFilter filter(n, n, 12, 3);
    const auto result = filter.apply(amplitudes, ranked, n);
    check(result.size() == 8193, "dense tie set");
    for (std::size_t i = 0; i < result.size(); ++i) check(result[i].bin == 4 * i, "dense rank");
    for (std::size_t i = 0; i < amplitudes.size(); ++i) amplitudes[i] = 1.0 / static_cast<double>(i + 1);
    same(filter.apply(amplitudes, {{0, 1}}, n), {{0, 1}});
}

template<class Error, class Function>
void rejects(Function fn) {
    try {
        fn();
    } catch (const Error&) {
        return;
    }
    throw std::runtime_error("invalid peak filter argument accepted");
}

void check_validation() {
    const double nan = std::numeric_limits<double>::quiet_NaN();
    for (double db : {-1., 240.1, nan}) {
        rejects<std::invalid_argument>([&] { PeakFilter bad(16, 10, db, 0); });
    }
    for (double hz : {-1., 5.1, nan}) {
        rejects<std::invalid_argument>([&] { PeakFilter bad(16, 10, 0, hz); });
    }
    rejects<std::invalid_argument>([] { PeakFilter bad(18, 1, 0, 0); });
    rejects<std::invalid_argument>([] { PeakFilter bad(16, 0, 0, 0); });
    PeakFilter filter(16, 16000, 0, 0);
    rejects<std::logic_error>([&] { filter.prominence_db(0); });
    rejects<std::out_of_range>([&] { filter.prominence_db(9); });
    rejects<std::invalid_argument>([&] { filter.apply(Values(8), {}, 0); });
    rejects<std::invalid_argument>([&] { filter.apply(Values(9, nan), {}, 0); });
    rejects<std::invalid_argument>([&] { filter.apply(Values(9, -1), {}, 0); });
    rejects<std::invalid_argument>([&] { filter.apply(Values(9), {{9, 1}}, 1); });
}

}  // namespace

int main() {
    try {
        check_random();
        check_edges();
        check_spacing();
        check_dense();
        check_validation();
        std::cout << "Peak filter tests passed (1536 reference frames)\n";
    } catch (const std::exception& error) {
        std::cerr << "Peak filter test failed: " << error.what() << '\n';
        return 1;
    }
}
