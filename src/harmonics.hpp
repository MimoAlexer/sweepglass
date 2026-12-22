#pragma once

#include <array>
#include <vector>

namespace sweepglass {

struct HarmonicFit {
    std::array<double, 16> amplitudes;  // Peak magnitudes for orders 1..count, then zeros.
    double dc, residual_rms;
};

// Joint least-squares fit of DC and the requested harmonic pairs. Each
// measurement consumes one complete unwindowed frame. The plan is immutable.
class HarmonicMeter {
public:
    HarmonicMeter(unsigned window, unsigned rate, double fundamental_hz, unsigned count);
    HarmonicFit measure(const std::vector<double>& samples) const;

private:
    struct Basis { double cosine, sine; };
    using Row = std::array<long double, 17>;
    using Matrix = std::array<Row, 17>;
    void factor(Matrix& gram, unsigned first) const;
    void solve(const Matrix& lower, Row& rhs, unsigned first) const;

    unsigned half_, count_;
    std::vector<Basis> basis_;
    Matrix even_{}, odd_{};
};

}  // namespace sweepglass
