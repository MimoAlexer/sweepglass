#include "frame_comparison.hpp"

#include <algorithm>
#include <cmath>
#include <limits>
#include <stdexcept>

namespace sweepglass {
namespace {

// Scale each signal independently by an exact power of two before squaring.
// Even if long double has only binary64 range, the smallest subnormal peak
// can be raised to 2^-51 without overflowing the multiplier.
struct Energy {
    int shift;
    long double scale;
    long double sum = 0;

    explicit Energy(long double peak)
        : shift(peak > 0 ? std::min(-std::ilogb(peak),
                                    std::numeric_limits<long double>::max_exponent - 1) : 0),
          scale(std::ldexp(1.0L, shift)) {}

    void add(long double x) {
        const auto scaled = x * scale;
        sum += scaled * scaled;
    }

    double rms(std::size_t count) const {
        return static_cast<double>(std::sqrt(sum / count) / scale);
    }
};

std::optional<double> ratio_db(const Energy& a, const Energy& b) {
    if (!a.sum || !b.sum) return std::nullopt;
    // The frame lengths cancel. Restore the relative binary exponents in
    // log space, without dividing possibly subnormal rounded RMS values.
    return static_cast<double>(10 * std::log10(a.sum / b.sum)
                               + 20 * (b.shift - a.shift) * std::log10(2.0L));
}

}  // namespace

FrameComparison compare_frame(const std::vector<double>& reference,
                              const std::vector<double>& input, std::size_t valid) {
    if (valid > reference.size() || valid > input.size()) {
        throw std::invalid_argument("comparison frame shorter than its valid sample count");
    }
    FrameComparison result{};
    if (!valid) return result;

    long double peak_r = 0, peak_x = 0, peak_d = 0;
    for (std::size_t i = 0; i < valid; ++i) {
        const long double r = reference[i], x = input[i];
        if (!(std::abs(r) <= 1 && std::abs(x) <= 1)) {
            throw std::invalid_argument("expected normalized samples for frame comparison");
        }
        peak_r = std::max(peak_r, std::abs(r));
        peak_x = std::max(peak_x, std::abs(x));
        const auto error = std::abs(x - r);
        if (error > peak_d) {
            peak_d = error;
            result.peak_offset = i;
        }
    }

    Energy ref(peak_r), test(peak_x), difference(peak_d);
    // As in stereo_features, center around the first observation before
    // averaging to retain one-code variations under large DC offsets.
    const long double r0 = reference[0], x0 = input[0];
    long double mean_r = 0, mean_x = 0;
    for (std::size_t i = 0; i < valid; ++i) {
        const long double r = reference[i], x = input[i];
        ref.add(r);
        test.add(x);
        difference.add(x - r);
        mean_r += (r - r0) * ref.scale;
        mean_x += (x - x0) * test.scale;
    }
    result.reference_rms = ref.rms(valid);
    result.input_rms = test.rms(valid);
    result.difference_rms = difference.rms(valid);
    result.difference_peak = static_cast<double>(peak_d);
    result.level_change_db = ratio_db(test, ref);
    result.signal_error_db = ratio_db(ref, difference);

    mean_r /= valid;
    mean_x /= valid;
    long double rr = 0, xx = 0, rx = 0;
    for (std::size_t i = 0; i < valid; ++i) {
        const auto r = (reference[i] - r0) * ref.scale - mean_r;
        const auto x = (input[i] - x0) * test.scale - mean_x;
        rr += r * r;
        xx += x * x;
        rx += r * x;
    }
    if (rr > 0 && xx > 0) {
        const auto rho = rx / (std::sqrt(rr) * std::sqrt(xx));
        result.correlation = static_cast<double>(std::clamp(rho, -1.0L, 1.0L));
    }
    return result;
}

}  // namespace sweepglass
