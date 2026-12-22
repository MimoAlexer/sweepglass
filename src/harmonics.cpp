#include "harmonics.hpp"
#include "window.hpp"

#include <cmath>
#include <stdexcept>

namespace sweepglass {

HarmonicMeter::HarmonicMeter(unsigned window, unsigned rate, double fundamental_hz, unsigned count)
    : half_(window / 2), count_(count) {
    if (!supported_window(window) || !rate || count < 2 || count > 16 ||
        !std::isfinite(fundamental_hz) || fundamental_hz < 2.0 * rate / window ||
        fundamental_hz * count > rate / 2.0 - static_cast<double>(rate) / window) {
        throw std::invalid_argument("invalid harmonic window, rate, fundamental or order count");
    }
    // On the centered grid, mirrored times are +/-(i+1/2). The even basis
    // includes DC and all cosines. Sines are odd, hence orthogonal to all
    // even columns. Each Gram matrix needs only one half of the frame.
    basis_.resize(half_ * count_);
    const long double pi = std::acos(-1.0L);
    even_[0][0] = half_;
    for (unsigned i = 0; i < half_; ++i) {
        auto* row = basis_.data() + i * count_;
        for (unsigned h = 1; h <= count_; ++h) {
            // Reduce to the closest half-turn before evaluating sin and cos.
            // The integer half-turn count times rate fits exactly in binary64.
            // FMA retains the small remainder even at a high harmonic order.
            const double multiplier = (2 * i + 1) * h;
            const double turns = std::round(multiplier * fundamental_hz / rate);
            const double remainder = std::fma(multiplier, fundamental_hz, -turns * rate);
            const long double angle = pi * remainder / rate;
            const double sign = (static_cast<unsigned>(turns) & 1u) ? -1.0 : 1.0;
            row[h - 1] = {sign * static_cast<double>(std::cos(angle)),
                          sign * static_cast<double>(std::sin(angle))};
            const long double c = row[h - 1].cosine, s = row[h - 1].sine;
            even_[h][0] += c;
            for (unsigned j = 1; j <= h; ++j) {
                even_[h][j] += c * row[j - 1].cosine;
                odd_[h][j] += s * row[j - 1].sine;
            }
        }
    }
    factor(even_, 0);
    factor(odd_, 1);
}

// The frequency limits separate the fitted lines and their reflections by
// at least two natural bins. Factor the two small positive definite systems
// once, storing each Cholesky factor in the lower triangle.
void HarmonicMeter::factor(Matrix& gram, unsigned first) const {
    for (unsigned h = first; h <= count_; ++h) {
        for (unsigned j = first; j <= h; ++j) {
            long double x = gram[h][j];
            for (unsigned k = first; k < j; ++k) x -= gram[h][k] * gram[j][k];
            if (j == h) {
                if (!(x > 0)) throw std::runtime_error("degenerate harmonic fit");
                gram[h][h] = std::sqrt(x);
            } else {
                gram[h][j] = x / gram[j][j];
            }
        }
    }
}

void HarmonicMeter::solve(const Matrix& lower, Row& rhs, unsigned first) const {
    for (unsigned h = first; h <= count_; ++h) {
        for (unsigned j = first; j < h; ++j) rhs[h] -= lower[h][j] * rhs[j];
        rhs[h] /= lower[h][h];
    }
    for (unsigned h = count_ + 1; h-- > first;) {
        for (unsigned j = h + 1; j <= count_; ++j) rhs[h] -= lower[j][h] * rhs[j];
        rhs[h] /= lower[h][h];
    }
}

HarmonicFit HarmonicMeter::measure(const std::vector<double>& samples) const {
    if (samples.size() != 2 * half_) {
        throw std::invalid_argument("harmonic fit requires a full window");
    }
    // Translate before averaging so a constant is exact, even with a large
    // offset and a signal only a few PCM32 counts above it.
    const long double origin = samples[0];
    const auto pair = [&](unsigned i) {
        const long double a = samples[half_ + i], b = samples[half_ - 1 - i];
        return std::array<long double, 2>{((a - origin) + (b - origin)) / 2, (a - b) / 2};
    };
    Row cosine{}, sine{};
    for (unsigned i = 0; i < half_; ++i) {
        const auto [e, o] = pair(i);
        if (!std::isfinite(e) || !std::isfinite(o)) {
            throw std::invalid_argument("non-finite harmonic sample");
        }
        cosine[0] += e;
        const auto* row = basis_.data() + i * count_;
        for (unsigned h = 1; h <= count_; ++h) {
            cosine[h] += e * row[h - 1].cosine;
            sine[h] += o * row[h - 1].sine;
        }
    }
    solve(even_, cosine, 0);
    solve(odd_, sine, 1);

    // Reconstruct the residual directly. Subtracting powers loses quiet
    // residuals on loud tones. Each mirrored pair contributes 2*(e² + o²).
    long double error = 0;
    for (unsigned i = 0; i < half_; ++i) {
        auto [e, o] = pair(i);
        e -= cosine[0];
        const auto* row = basis_.data() + i * count_;
        for (unsigned h = 1; h <= count_; ++h) {
            e -= cosine[h] * row[h - 1].cosine;
            o -= sine[h] * row[h - 1].sine;
        }
        error += e * e + o * o;
    }
    HarmonicFit result{};
    result.dc = static_cast<double>(origin + cosine[0]);
    result.residual_rms = static_cast<double>(std::sqrt(error / half_));
    for (unsigned h = 1; h <= count_; ++h) {
        result.amplitudes[h - 1] = static_cast<double>(std::hypot(cosine[h], sine[h]));
    }
    return result;
}

}  // namespace sweepglass
