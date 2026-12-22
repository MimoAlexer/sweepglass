#include "envelope.hpp"

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <iostream>
#include <limits>
#include <random>
#include <stdexcept>
#include <vector>

namespace {

using sweepglass::Envelope;

void check(bool pass, const char* message) {
    if (!pass) throw std::runtime_error(message);
}

void near(double actual, double expected, const char* message) {
    check(std::abs(actual - expected) <= 2e-15 * std::abs(expected), message);
}

template<class Error, class Function>
void rejects(Function fn, const char* message) {
    try {
        fn();
    } catch (const Error&) {
        return;
    }
    throw std::runtime_error(message);
}

void check_examples() {
    Envelope e(10, 3);
    for (double x : {-0.5, -1., -1., -0.5, 1., 0.5, 1., 0., 0., 0.}) e.add(x);
    const auto& bins = e.finish();
    check(bins.size() == 3 && bins[0].start == 0 && bins[0].end == 4 &&
          bins[1].start == 4 && bins[1].end == 7 && bins[2].start == 7 &&
          bins[2].end == 10, "uneven boundaries");
    check(bins[0].minimum_index == 1 && bins[0].maximum_index == 0 &&
          bins[0].minimum == -1 && bins[0].maximum == -0.5, "early negative ties");
    check(bins[1].minimum_index == 5 && bins[1].maximum_index == 4 &&
          bins[1].minimum == 0.5 && bins[1].maximum == 1, "selection-relative ties");
    check(bins[2].minimum_index == 7 && bins[2].maximum_index == 7 &&
          bins[2].rms == 0 && bins[2].dc_offset == 0, "silence after a loud column");
    near(bins[0].dc_offset, -0.75, "signed mean");
    near(bins[0].rms, std::sqrt(0.625), "raw RMS includes DC");
    near(bins[1].rms, std::sqrt(0.75), "new column energy");
    check(&bins == &e.finish(), "stable repeated finish");
}

void check_reference(unsigned n, unsigned columns, std::mt19937& rng) {
    const unsigned width = std::min(n, columns);
    Envelope e(n, columns);
    std::vector<int> codes(n);
    for (int& code : codes) {
        code = static_cast<int>(rng() % 33) - 16;
        e.add(code / 16.0);
    }
    const auto& bins = e.finish();
    check(bins.size() == width, "width clamp");
    unsigned i = 0;
    for (unsigned k = 0; k < width; ++k) {
        const auto first = i;
        std::int64_t sum = 0, squares = 0;
        // Group by the direct sample-to-column map, independently of the
        // production boundary calculation. Small fixture products fit in 64 bits.
        while (i < n && static_cast<std::uint64_t>(i) * width / n == k) {
            sum += codes[i];
            squares += codes[i] * codes[i];
            ++i;
        }
        const auto& b = bins[k];
        check(i > first && b.start == first && b.end == i, "reference coverage");
        const auto lo = std::min_element(codes.begin() + first, codes.begin() + i);
        const auto hi = std::max_element(codes.begin() + first, codes.begin() + i);
        check(b.minimum == *lo / 16.0 && b.maximum == *hi / 16.0 &&
              b.minimum_index == static_cast<std::uint64_t>(lo - codes.begin()) &&
              b.maximum_index == static_cast<std::uint64_t>(hi - codes.begin()),
              "reference extrema and first occurrences");
        const double count = i - first;
        near(b.dc_offset, static_cast<double>(sum) / (count * 16), "reference mean");
        near(b.rms, std::sqrt(static_cast<double>(squares) / count) / 16, "reference RMS");
    }
    check(i == n, "all samples covered");
}

void check_precision() {
    const double tiny = std::ldexp(1.0, -100);
    Envelope cancel(3, 1);
    cancel.add(1);
    cancel.add(tiny);
    cancel.add(-1);
    near(cancel.finish()[0].dc_offset, tiny / 3, "residual between opposite peaks");

    constexpr unsigned n = 1u << 18;
    const double small = std::ldexp(1.0, -32);
    Envelope energy(n + 1, 1);
    energy.add(1);
    for (unsigned i = 0; i < n; ++i) energy.add(small);
    const auto& bin = energy.finish()[0];
    near(bin.rms, std::sqrt((1 + n * small * small) / (n + 1)), "accumulated quiet power");
    near(bin.dc_offset, (1 + n * small) / (n + 1), "accumulated quiet samples");
}

void check_errors() {
    rejects<std::invalid_argument>([] { Envelope e(0, 1); }, "accepted empty input");
    rejects<std::invalid_argument>([] { Envelope e(1, 0); }, "accepted zero columns");
    rejects<std::invalid_argument>([] { Envelope e(1, 16385); }, "accepted excess columns");
    Envelope e(3, 2);
    e.add(0.5);
    rejects<std::underflow_error>([&] { e.finish(); }, "accepted partial column");
    for (double x : {-1.1, 1.1, std::numeric_limits<double>::quiet_NaN(),
                     std::numeric_limits<double>::infinity()}) {
        rejects<std::invalid_argument>([&] { e.add(x); }, "accepted invalid sample");
    }
    e.add(-0.5);
    rejects<std::underflow_error>([&] { e.finish(); }, "accepted missing final column");
    e.add(1);
    rejects<std::overflow_error>([&] { e.add(0); }, "accepted extra sample");
    const auto& bins = e.finish();
    check(bins[0].dc_offset == 0 && bins[0].rms == 0.5 && bins[1].minimum_index == 2 &&
          bins[1].maximum == 1, "failed operations changed state");
    rejects<std::overflow_error>([&] { e.add(-1); }, "accepted sample after finish");
    check(&e.finish() == &bins && bins[1].minimum == 1, "finished bins changed");

    // Constructor must allocate only the display bins even at the largest count.
    Envelope huge(std::numeric_limits<std::uint64_t>::max(), 16384);
    huge.add(-1);
    rejects<std::underflow_error>([&] { huge.finish(); }, "huge sample count truncated");
}

}  // namespace

int main() {
    try {
        check_examples();
        check_errors();
        check_precision();
        std::mt19937 rng(817);
        for (unsigned n = 1; n <= 96; ++n) {
            for (unsigned w = 1; w <= 100; ++w) check_reference(n, w, rng);
        }
        check_reference(16384, 16384, rng);
        check_reference(65537, 16384, rng);
        check_reference(32771, 1152, rng);
        std::cout << "Envelope tests passed (9603 reference layouts)\n";
    } catch (const std::exception& error) {
        std::cerr << "Envelope test failed: " << error.what() << '\n';
        return 1;
    }
}
