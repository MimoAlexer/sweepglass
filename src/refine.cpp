#include "refine.hpp"

#include <algorithm>
#include <cmath>
#include <limits>
#include <stdexcept>

namespace sweepglass {
namespace {
const double pi = std::acos(-1.0);
constexpr double limit = 0.502;

double sinc(double x) {
    return x == 0 ? 1 : std::sin(x) / x;
}
}

HannEstimator::HannEstimator(std::size_t fft, std::size_t window) : half_(fft / 2) {
    if (fft < 16 || fft > 65536 || (fft & (fft - 1)) != 0) {
        throw std::invalid_argument("FFT size must be a power of two from 16 to 65536");
    }
    if (window == 0) window = fft;
    if (window < 16 || window > fft || window % 2 != 0) {
        throw std::invalid_argument("Hann window must be an even length from 16 to the FFT size");
    }
    stride_ = (fft + window / 2) / window;
    guard_ = (3 * fft + window - 1) / window;
    step_ = static_cast<double>(window) / static_cast<double>(fft);
    spacing_ = static_cast<double>(stride_) * step_;
    h_ = pi / static_cast<double>(window);
    sin_h_ = std::sin(h_);
    sin_2h_ = std::sin(2.0 * h_);
    cos_2h_ = std::cos(2.0 * h_);
    if (spacing_ != 1) max_imbalance_ = sides(limit).imbalance;
}

// Exact coherent-amplitude response at a nonnegative offset in natural
// Hann bins. The shifted form factors sin²(h) - sin²(h*d) into
// sin(h*(1-d))*sin(h*(1+d)), cancelling the removable zero at d = 1.
double HannEstimator::response(double d) const {
    if (d == 0) return 1;
    if (d == 1) return 0.5;
    const auto t = h_ * d;
    if (d < 0.5) {
        const auto s = std::sin(t) / sin_h_;
        return sinc(pi * d) * (t / std::tan(t)) / (1 - s * s);
    }
    const auto y = 1 - d;
    return (sinc(pi * y) / sinc(h_ * y)) * (sin_h_ / std::tan(t)) *
           (sin_h_ / std::sin(h_ * (1 + d)));
}

HannEstimator::Sides HannEstimator::sides(double offset) const {
    const auto d = step_ * offset;
    const auto near = response(spacing_ - d);
    const auto far = response(spacing_ + d);
    return {(near - far) / (near + far), near + far};
}

std::optional<Estimate> HannEstimator::fractional_fit(double left, double center, double right) const {
    const auto l = left / center, r = right / center;
    if (l + r == 0) return std::nullopt;
    const auto target = std::abs(r - l) / (l + r);
    constexpr auto epsilon = std::numeric_limits<double>::epsilon();
    if (target > max_imbalance_ + 8 * epsilon) return std::nullopt;

    // Both samples lie inside the main lobe. The near side rises and
    // the far side falls as the nonnegative offset grows. Keep a bracket
    // and fall back to bisection if the secant step stops making progress.
    double low = 0, high = limit;
    double previous = 0, residual = -target;
    double x = high * std::min(1.0, target / max_imbalance_);
    auto model = sides(x);
    for (unsigned i = 0; i < 56; ++i) {
        const auto error = model.imbalance - target;
        if (std::abs(error) <= 4 * epsilon) break;
        if (error > 0) high = x;
        else low = x;
        double next = (low + high) / 2;
        if (i < 8 && error != residual) {
            const auto secant = x - error * (x - previous) / (error - residual);
            if (secant > low && secant < high) next = secant;
        }
        if (next == x) break;
        previous = x;
        residual = error;
        x = next;
        model = sides(x);
    }

    // The fit used only the two sides. Their combined height relative
    // to the center independently tests the single-tone shape.
    const auto peak = response(x * step_);
    if (std::abs(l + r - model.sum / peak) > 0.01) return std::nullopt;
    const auto displayed = std::copysign(std::min(x, 0.5), r - l);
    const auto amplitude = center / (x <= 0.5 ? peak : response(0.5 * step_));
    if (!std::isfinite(amplitude)) return std::nullopt;
    return Estimate{displayed, amplitude};
}

std::optional<Estimate> HannEstimator::estimate(const std::vector<double>& amplitudes,
                                                 std::size_t bin) const {
    // Near DC and Nyquist the mirrored lobe of a real tone can dominate.
    if (amplitudes.size() != half_ + 1 || bin < guard_ || bin > half_ - guard_) {
        return std::nullopt;
    }
    const double center = amplitudes[bin];
    // Sample about one natural interval either side. On a padded grid those
    // samples alone do not establish a local maximum at the displayed bin.
    const double left = amplitudes[bin - stride_];
    const double right = amplitudes[bin + stride_];
    if (stride_ != 1 && !(amplitudes[bin - 1] >= 0.0 && amplitudes[bin - 1] <= center &&
                          amplitudes[bin + 1] >= 0.0 && amplitudes[bin + 1] <= center)) {
        return std::nullopt;
    }
    if (!std::isfinite(center) || !(center > 0.0 && left >= 0.0 && right >= 0.0 &&
                                    center >= left && center >= right)) {
        return std::nullopt;
    }

    // The step is a binary fraction, so an integral stride gives exactly 1.
    if (spacing_ != 1) return fractional_fit(left, center, right);

    // For a periodic Hann and one isolated complex tone with offset d,
    // z = tan(h*d) obeys two identities for the neighbor/center ratios:
    // r*(sin(2h)-z*cos(2h)) = sin(2h)*(1+z*z)/2 + z
    // l*(sin(2h)+z*cos(2h)) = sin(2h)*(1+z*z)/2 - z.
    // Subtract to find z. Add to test the single-tone shape independently.
    const double l = left / center;
    const double r = right / center;
    const double diff = r - l;
    const double denom = 2.0 + cos_2h_ * (r + l);
    const double z = sin_2h_ * diff / denom;
    const double residual = (r + l) - cos_2h_ * diff * diff / denom - (1.0 + z * z);
    const double scale = static_cast<double>(stride_);
    const double offset = (std::atan(z) / h_) * scale;
    if (std::abs(residual) > 0.01 || std::abs(offset) > 0.502) {
        return std::nullopt;
    }

    // Permit slight half-bin overshoot from rounding and the mirrored lobe.
    const double displayed = std::clamp(offset, -0.5, 0.5);
    const double d = displayed / scale;  // Gain uses natural Hann intervals.
    if (std::abs(d) < 1e-8) {
        return Estimate{displayed, center};  // The inverse response tends to one.
    }
    const double t = h_ * d;
    const double s = std::sin(t) / sin_h_;
    const double phase = pi * d;
    // Invert the finite-length periodic Hann response at the reported offset.
    const double gain = (1.0 - s * s) * (std::tan(t) / t) * (phase / std::sin(phase));
    const double amplitude = center * gain;
    if (!std::isfinite(amplitude)) {
        return std::nullopt;
    }
    return Estimate{displayed, amplitude};
}

}  // namespace sweepglass
