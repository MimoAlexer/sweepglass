#pragma once

#include <cstddef>
#include <cstdint>
#include <optional>

namespace sweepglass {

class ErrorRanges;

struct ComparisonStats {
    std::uint64_t samples, changed_samples, exceeded_samples, peak_offset;
    std::optional<std::uint64_t> first_exceeded_offset, last_exceeded_offset;
    double reference_rms, input_rms, difference_rms, difference_peak;
    double difference_mean, difference_mae;
    std::optional<double> level_change_db, signal_error_db, correlation;
};

// Compare synchronous normalized samples. Offsets count from the beginning
// of the stream. Each result is a snapshot and does not reset the meter.
class ComparisonMeter {
public:
    explicit ComparisonMeter(double error_limit, ErrorRanges* ranges = nullptr);
    void write(const double* reference, const double* input, std::size_t count);
    ComparisonStats result() const;

private:
    struct Sum {
        long double total = 0, correction = 0;
        void add(long double term);
        void scale(long double factor);
        long double value() const { return total + correction; }
    };

    struct Energy {
        Sum squares;
        long double peak = 0, scale = 1;
        int shift = 0;
        long double add(long double sample);
        double rms(std::uint64_t count) const;
        std::optional<double> ratio_db(const Energy& other) const;
    };

    struct Channel {
        Energy energy;
        long double origin = 0;
        Sum mean, variance;
        long double update(double x, long double inverse, Sum& covariance);
    };

    ErrorRanges* ranges_;
    double limit_, peak_tail_ = 0;
    ComparisonStats stats_{};
    Channel reference_, input_;
    Energy difference_;
    Sum signed_sum_, absolute_sum_, covariance_;
};

}  // namespace sweepglass
