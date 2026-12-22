#include "comparison_meter.hpp"
#include "error_ranges.hpp"

#include <algorithm>
#include <cmath>
#include <limits>
#include <stdexcept>

namespace sweepglass {

ComparisonMeter::ComparisonMeter(double error_limit, ErrorRanges* ranges) : ranges_(ranges), limit_(error_limit) {
    if (!(limit_ >= 0 && limit_ <= 2)) {
        throw std::invalid_argument("comparison error limit must be between 0 and 2");
    }
}

void ComparisonMeter::Sum::add(long double term) {
    const auto next = total + term;
    correction += std::abs(total) >= std::abs(term) ? (total - next) + term : (term - next) + total;
    total = next;
}

void ComparisonMeter::Sum::scale(long double factor) {
    total *= factor;
    correction *= factor;
}

// Match compare_frame's independent power-of-two scales. When a louder
// sample expands a channel's range, convert its old moments into the new
// units. Two successive multiplications avoid squaring a huge scale factor.
long double ComparisonMeter::Energy::add(long double sample) {
    long double factor = 1;
    const auto magnitude = std::abs(sample);
    if (magnitude > peak) {
        peak = magnitude;
        const auto exponent = std::min(-std::ilogb(peak),
                                       std::numeric_limits<long double>::max_exponent - 1);
        if (exponent != shift) {
            const auto next = std::ldexp(1.0L, exponent);
            factor = next / scale;
            squares.scale(factor);
            squares.scale(factor);
            shift = exponent;
            scale = next;
        }
    }
    const auto scaled = sample * scale;
    squares.add(scaled * scaled);
    return factor;
}

double ComparisonMeter::Energy::rms(std::uint64_t count) const {
    return static_cast<double>(std::sqrt(squares.value() / count) / scale);
}

std::optional<double> ComparisonMeter::Energy::ratio_db(const Energy& other) const {
    const auto a = squares.value(), b = other.squares.value();
    if (!a || !b) return std::nullopt;
    return static_cast<double>(10 * std::log10(a / b) + 20 * (other.shift - shift) * std::log10(2.0L));
}

long double ComparisonMeter::Channel::update(double x, long double inverse, Sum& covariance) {
    const auto factor = energy.add(x);
    if (factor != 1) {
        mean.scale(factor);
        variance.scale(factor);
        variance.scale(factor);
        covariance.scale(factor);
    }

    // Center relative to the first sample. Welford's update then sees the
    // variations directly even on a near-full-scale constant background.
    const auto delta = ((x - origin) * energy.scale - mean.total) - mean.correction;
    mean.add(delta * inverse);
    variance.add(delta * delta * (1 - inverse));
    return delta;
}

void ComparisonMeter::write(const double* reference, const double* input, std::size_t count) {
    if (count && (!reference || !input)) throw std::invalid_argument("missing comparison samples");
    if (count > std::numeric_limits<std::uint64_t>::max() - stats_.samples ||
        count > std::numeric_limits<std::size_t>::max() / sizeof(double)) {
        throw std::overflow_error("comparison sample count overflow");
    }
    // Validate the whole block before changing any stream statistics.
    for (std::size_t i = 0; i < count; ++i) {
        if (!(std::abs(reference[i]) <= 1 && std::abs(input[i]) <= 1)) {
            throw std::invalid_argument("expected normalized comparison samples");
        }
    }
    if (count && !stats_.samples) {
        reference_.origin = reference[0];
        input_.origin = input[0];
    }

    for (std::size_t i = 0; i < count; ++i) {
        const double r = reference[i], x = input[i];
        const auto index = stats_.samples++;
        if (x != r) ++stats_.changed_samples;

        // FastTwoSum: with |a| >= |b| the exact magnitude is d + tail.
        // Even long double alone can round 1 + denorm_min to exactly 1.
        double a = std::abs(x), b = std::abs(r);
        if (a < b) std::swap(a, b);
        if (std::signbit(x) == std::signbit(r)) b = -b;
        const double d = a + b;
        const double tail = b - (d - a);
        if (d > limit_ || (d == limit_ && tail > 0)) {
            if (!stats_.exceeded_samples) stats_.first_exceeded_offset = index;
            ++stats_.exceeded_samples;
            stats_.last_exceeded_offset = index;
            if (ranges_) ranges_->add(index, d, tail);
        }
        if (d > stats_.difference_peak || (d == stats_.difference_peak && tail > peak_tail_)) {
            stats_.difference_peak = d;
            stats_.peak_offset = index;
            peak_tail_ = tail;
        }

        absolute_sum_.add(d);
        signed_sum_.add(x < r ? -d : d);
        if (tail) {
            absolute_sum_.add(tail);
            signed_sum_.add(x < r ? -tail : tail);
        }
        difference_.add(static_cast<long double>(d) + tail);

        const auto inverse = 1.0L / stats_.samples;
        const auto dr = reference_.update(r, inverse, covariance_);
        const auto dx = input_.update(x, inverse, covariance_);
        covariance_.add(dr * dx * (1 - inverse));
    }
}

ComparisonStats ComparisonMeter::result() const {
    auto result = stats_;
    const auto n = result.samples;
    if (!n) return result;
    result.reference_rms = reference_.energy.rms(n);
    result.input_rms = input_.energy.rms(n);
    result.difference_rms = difference_.rms(n);
    result.difference_mean = static_cast<double>(signed_sum_.value() / n);
    result.difference_mae = static_cast<double>(absolute_sum_.value() / n);
    result.level_change_db = input_.energy.ratio_db(reference_.energy);
    result.signal_error_db = reference_.energy.ratio_db(difference_);
    const auto rr = reference_.variance.value(), xx = input_.variance.value();
    if (rr > 0 && xx > 0) {
        const auto rho = covariance_.value() / (std::sqrt(rr) * std::sqrt(xx));
        result.correlation = static_cast<double>(std::clamp(rho, -1.0L, 1.0L));
    }
    return result;
}

}  // namespace sweepglass
