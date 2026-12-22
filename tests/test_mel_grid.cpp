#include "axis.hpp"
#include "mel.hpp"

#include <algorithm>
#include <cmath>
#include <iomanip>
#include <iostream>
#include <limits>
#include <sstream>
#include <stdexcept>

namespace {
using namespace sweepglass;

void check(bool ok, const char* message) {
    if (!ok) throw std::runtime_error(message);
}

void all_heights() {
    for (unsigned bands = 1; bands <= 256; ++bands) {
        const MelBank bank(16, 11200, 0, 7, 16, bands);
        const FrequencyAxis full(0, bands - 1, 0, false);
        const auto ticks = full.ticks();
        check(full.height() == bands && ticks.front() == 0 && ticks.back() == bands - 1,
              "Mel ticks must include both outer filter centers");
        for (unsigned limit = 1; limit <= 256; ++limit) {
            const FrequencyAxis axis(0, bands - 1, limit, false);
            const unsigned h = std::min(limit, bands);
            check(axis.height() == h && axis.bins() == bands && axis.first() == 0, "raster dimensions");
            for (unsigned r = 0; r < h; ++r) {
                const auto span = axis.row(r);
                const auto first = (r * bands + h - 1) / h;
                const auto end = ((r + 1) * bands + h - 1) / h;
                check(span.first == first && span.last + 1 == end, "row partition");
                for (unsigned k = first; k < end; ++k) {
                    check(k * h / bands == r, "filter assigned to wrong row");
                }
            }
            // SVG ticks stay on full-resolution centers even when several
            // tick marks describe filters pooled into one raster row.
            check(axis.ticks() == ticks, "pooling changed tick selection");
            double previous_y = -1, previous_hz = 0;
            for (auto k : ticks) {
                const double y = axis.position(k), hz = bank.filters().at(k).center_hz;
                check(y == (2 * k + 1) / (2. * bands) && y > previous_y && y > 0 && y < 1,
                      "ticks must be distinct ordered filter centers");
                check(hz > previous_hz, "physical tick centers out of order");
                previous_y = y;
                previous_hz = hz;
            }
        }
    }
}

// Seven significant digits distinguish selected ticks even in a one-bin
// selection high on the grid. Test the precision separately from the renderer.
double rounded(double hz, unsigned digits) {
    std::ostringstream s;
    s << std::setprecision(static_cast<int>(digits)) << hz;
    return std::stod(s.str());
}

void centers(unsigned rate, unsigned first, unsigned last, unsigned bands) {
    const MelBank bank(65536, rate, first, last, 16, bands);
    const FrequencyAxis axis(0, bands - 1, 1, false);
    const auto& filters = bank.filters();
    const long double step = rate / 65536.L;
    const auto base = first * step;
    const auto span = std::log1p((last - first) * step / (base + 700));
    for (unsigned k = 0; k < bands; ++k) {
        const auto expected = base + (base + 700) * std::expm1(span * (k + 1) / (bands + 1));
        const auto& f = filters[k];
        check(f.lower_hz < f.center_hz && f.center_hz < f.upper_hz
              && std::abs(f.center_hz - expected) <= 5e-15L * expected, "analytic Mel center");
        if (last == first + 1) check(f.bins == 0, "adjacent endpoints have no positive weights");
    }
    double previous = 0;
    for (unsigned k : axis.ticks()) {
        const double label = rounded(filters[k].center_hz, 7);
        check(label > previous, "indistinguishable frequency labels");
        previous = label;
    }
}

void extremes() {
    constexpr auto highest = std::numeric_limits<unsigned>::max();
    for (unsigned rate : {1u, 24000u, highest}) {
        for (unsigned bands = 1; bands <= 256; ++bands) {
            centers(rate, 0, 1, bands);
            centers(rate, 32767, 32768, bands);
        }
        centers(rate, 0, 32768, 256);
        centers(rate, 443, 12457, 40);
    }
    // A four-step neighborhood with two occupied interior bins.
    centers(48000, 32765, 32768, 15);
    const MelBank narrow(65536, 24000, 32767, 32768, 65536, 15);
    const auto& f = narrow.filters();
    check(rounded(f[0].center_hz, 6) == rounded(f[2].center_hz, 6) &&
          rounded(f[0].center_hz, 7) != rounded(f[2].center_hz, 7), "narrow-grid precision witness");
}
}  // namespace

int main() {
    all_heights();
    extremes();
    std::cout << "Mel grid tests passed for 65536 band and height combinations\n";
}
