#include "reassigned_grid.hpp"

#include <iostream>
#include <limits>

namespace {
using namespace sweepglass;
using U64 = std::uint64_t;
constexpr auto maximum = std::numeric_limits<U64>::max();
constexpr auto huge = std::numeric_limits<double>::max();

void check(bool ok, const char* what) {
    if (!ok) throw std::runtime_error(what);
}

template<class Op> void reject(Op op) {
    try { op(); } catch (const std::invalid_argument&) { return; }
    throw std::runtime_error("invalid reassigned grid parameter accepted");
}

// Compute floor(frame * width / frames) by repeated modular addition.
// The remainder never reaches frames, even for a UINT64_MAX timeline.
unsigned reference(U64 frame, unsigned width, U64 frames) {
    U64 remainder = 0;
    unsigned result = 0;
    for (unsigned j = 0; j < width; ++j) {
        if (remainder >= frames - frame) {
            remainder -= frames - frame;
            ++result;
        } else {
            remainder += frame;
        }
    }
    return result;
}

void columns() {
    const FrequencyAxis axis(0, 16, 0, false);
    const ReassignedGrid grid(axis, 101, 101, 32, 16, 3, 48000);
    for (int move = -10; move <= 10; ++move) {
        const auto step = static_cast<unsigned>(50 + move);
        const auto tie = 8 + 3 * (move + .5);
        check(grid.column(50, tie) == step + 1, "half-frame tie");
        check(grid.column(50, tie - 3 * 5e-9) == step + 1, "snap just below half");
        check(grid.column(50, tie - 3 * 2e-8) == step, "outside snap range");
        check(grid.column(50, tie + 3 * 2e-8) == step + 1, "above half");
    }
    check(grid.column(0, -huge) == 0 && grid.column(100, huge) == 100, "frame clamping");
    check(grid.column(7, 0) == 4 && grid.column(99, 16) == 100, "odd-hop grid");
    const ReassignedGrid one(axis, 1, 1, 32, 32, 1, 8000);
    check(one.column(0, -huge) == 0 && one.column(0, huge) == 0, "single frame");

    // A difference of one frame at the exact midpoint cannot survive a
    // conversion of the source index to a double.
    constexpr U64 midpoint = U64{1} << 63;
    const ReassignedGrid split(axis, maximum, 2, 32, 32, 2, 48000);
    check(split.column(midpoint - 1, 16) == 0 && split.column(midpoint - 1, 17) == 1 &&
          split.column(midpoint, 15) == 1 && split.column(midpoint, 14) == 0,
          "64-bit boundary displacement");

    for (U64 n : {U64{97}, midpoint + 1001, maximum - 1, maximum}) {
        for (unsigned width : {1u, 7u, 73u}) {
            const ReassignedGrid pooled(axis, n, width, 32, 16, 1, 1);
            for (U64 i : {U64{0}, U64{1}, n / 3, n / 2, n - 2, n - 1}) {
                for (U64 step : {U64{0}, U64{1}, U64{13}, U64{58}}) {
                    const auto right = step > n - 1 - i ? n - 1 : i + step;
                    const auto left = step > i ? 0 : i - step;
                    check(pooled.column(i, 8. + static_cast<double>(step)) == reference(right, width, n),
                          "pooled right shift");
                    check(pooled.column(i, 8. - static_cast<double>(step)) == reference(left, width, n),
                          "pooled left shift");
                }
                check(pooled.column(i, huge) == width - 1 && pooled.column(i, -huge) == 0,
                      "large finite displacement");
            }
        }
    }
    const ReassignedGrid big(axis, maximum, 1048576, 32, 16, 1, 1);
    check(big.column(maximum - 2, 9) == 1048575, "maximum width");
    check(big.column(0, 0x1p64) == 1048575 && big.column(maximum - 1, -0x1p64) == 0,
          "unsigned conversion boundary");
}

void frequency_ties() {
    // Keep a temporary axis to ensure the inverse has an independent lifetime.
    const ReassignedGrid grid(FrequencyAxis(3, 9, 0, false), 100, 10, 64, 32, 8, 48000);
    const auto row = [&](double bin) {
        const auto span = grid.rows(bin * 750);
        if (!span) return -1;
        check(span->first == span->last, "uncropped row duplication");
        return static_cast<int>(span->first);
    };
    check(row(2.5 - 2e-8) == -1 && row(2.5 - 5e-9) == 0 && row(2.5) == 0, "lower crop boundary");
    check(row(4.5 - 2e-8) == 1 && row(4.5 - 5e-9) == 2 && row(4.5) == 2, "bin midpoint");
    check(row(9.5 - 2e-8) == 6 && row(9.5 - 5e-9) == -1 && row(9.5) == -1, "upper crop boundary");
    check(!grid.rows(huge) && !grid.rows(-huge), "far outside frequency crop");

    const ReassignedGrid full(FrequencyAxis(0, 32, 0, false), 1, 1, 64, 16, 1, 64);
    check(full.rows(-.5).value().first == 0 && !full.rows(-.500001), "negative half-bin tie");
    check(full.rows(32.499).value().last == 32 && !full.rows(32.5), "Nyquist half-bin tie");
}

void inverse(unsigned first, unsigned last, unsigned max_height, bool log, bool repeated) {
    const FrequencyAxis axis(first, last, max_height, log);
    const ReassignedGrid grid(axis, 100, 10, 65536, 512, 128, 65536);
    std::size_t forward = 0, reverse = 0;
    bool duplicate = false;
    // Every forward (row, bin) pair must be included in the inverse.
    for (unsigned r = 0; r < axis.height(); ++r) {
        const auto bins = axis.row(r);
        for (unsigned k = bins.first; k <= bins.last; ++k) {
            const auto rows = grid.rows(k);
            check(rows && rows->first <= r && r <= rows->last, "missing forward assignment");
            ++forward;
        }
    }
    // Every returned row must in turn contain the bin, including the
    // expanded logarithmic rows whose centers had no original bin.
    for (unsigned k = axis.first(); k <= last; ++k) {
        const auto rows = grid.rows(k).value();
        check(rows.first <= rows.last && rows.last < axis.height(), "inverse span bounds");
        if (rows.last != rows.first) duplicate = true;
        for (unsigned r = rows.first; r <= rows.last; ++r) {
            const auto bins = axis.row(r);
            check(bins.first <= k && k <= bins.last, "spurious inverse row");
            ++reverse;
        }
    }
    check(forward == reverse && duplicate == repeated, "inverse map coverage");
    check(!grid.rows(static_cast<double>(axis.first()) - 1) && !grid.rows(last + 1),
          "inverse map crop");
}

void validation() {
    const FrequencyAxis axis(0, 8, 0, false);
    reject([&] { ReassignedGrid grid(axis, 0, 1, 16, 16, 1, 1); });
    reject([&] { ReassignedGrid grid(axis, 1, 0, 16, 16, 1, 1); });
    reject([&] { ReassignedGrid grid(axis, maximum, 1048577, 16, 16, 1, 1); });
    reject([&] { ReassignedGrid grid(axis, 1, 1, 17, 16, 1, 1); });
    reject([&] { ReassignedGrid grid(axis, 1, 1, 16, 32, 1, 1); });
    reject([&] { ReassignedGrid grid(axis, 1, 1, 16, 16, 0, 1); });
    reject([&] { ReassignedGrid grid(axis, 1, 1, 16, 16, 17, 1); });
    reject([&] { ReassignedGrid grid(axis, 1, 1, 16, 16, 1, 0); });
    reject([&] { ReassignedGrid grid(FrequencyAxis(7, 9, 0, false), 1, 1, 16, 16, 1, 1); });
    const ReassignedGrid grid(axis, 1, 1, 16, 16, 1, 1);
    reject([&] { grid.column(1, 0); });
    const auto inf = std::numeric_limits<double>::infinity();
    for (double value : {inf, -inf, std::numeric_limits<double>::quiet_NaN()}) {
        reject([&] { grid.column(0, value); });
        check(!grid.rows(value), "non-finite bin");
    }
}
}  // namespace

int main() {
    validation();
    columns();
    frequency_ties();
    inverse(0, 32768, 0, false, false);
    inverse(4, 128, 17, false, false);
    inverse(0, 32768, 0, true, true);
    inverse(3, 1024, 127, true, true);
    inverse(13, 13, 1, true, false);
    inverse(1, 128, 1, true, false);
    std::cout << "Reassigned grid tests passed\n";
}
