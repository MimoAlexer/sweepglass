#pragma once

#include <cstddef>
#include <cstdint>
#include <functional>
#include <vector>

namespace sweepglass {

// Two successive symmetric regressions, each with its own replicated
// endpoints. Before finish(), output lags the input by 2 * radius frames.
class MfccDelta {
public:
    // Frame numbers start at zero. Consume or copy both vectors in the callback.
    using Sink = std::function<void(std::uint64_t frame, const std::vector<double>& delta,
                                    const std::vector<double>& acceleration)>;
    MfccDelta(unsigned count, unsigned radius, Sink output);
    void add(const std::vector<double>& coefficients);
    void finish();

private:
    std::size_t offset(std::uint64_t frame) const;
    void regress(const std::vector<double>& ring, std::uint64_t length,
                 std::uint64_t frame, double* destination);
    void advance();
    void emit();

    unsigned count_, radius_;
    Sink output_;
    long double denominator_;
    std::uint64_t frames_ = 0, computed_ = 0, emitted_ = 0;
    bool closed_ = false;
    std::vector<double> coefficients_, differences_, delta_, acceleration_;
    std::vector<long double> sums_;
};

}  // namespace sweepglass
