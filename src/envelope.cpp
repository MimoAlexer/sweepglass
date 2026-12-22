#include "envelope.hpp"

#include <algorithm>
#include <cmath>
#include <limits>
#include <stdexcept>

namespace sweepglass {
namespace {

// First i for which floor(i * width / samples) >= k. Splitting off the
// quotient bounds the remaining product by width squared, even for RF64.
constexpr std::uint64_t boundary(std::uint64_t samples, unsigned width, unsigned k) {
    return k * (samples / width) + (k * (samples % width) + width - 1) / width;
}

// Exact large-count cases that cannot feasibly be streamed in a unit test.
constexpr auto largest = std::numeric_limits<std::uint64_t>::max();
static_assert(boundary(largest, 16384, 16384) == largest);
static_assert(boundary(largest, 16384, 16383) == 18445618173802708992ULL);
static_assert(boundary(largest / 2, 16381, 12345) == 6950889920943300613ULL);

}  // namespace

Envelope::Envelope(std::uint64_t samples, unsigned columns) {
    if (!samples || !columns || columns > 16384) {
        throw std::invalid_argument("waveform needs samples and 1 to 16384 columns");
    }
    const auto width = static_cast<unsigned>(std::min<std::uint64_t>(samples, columns));
    bins_.resize(width);
    std::uint64_t start = 0;
    for (unsigned k = 0; k < width; ++k) {
        auto& bin = bins_[k];
        bin.start = bin.minimum_index = bin.maximum_index = start;
        bin.end = boundary(samples, width, k + 1);
        start = bin.end;
    }
}

void Envelope::Sum::add(long double x) {
    // Neumaier summation also retains small residuals between opposite peaks.
    const long double next = total + x;
    correction += std::abs(total) >= std::abs(x) ? (total - next) + x : (x - next) + total;
    total = next;
}

void Envelope::add(double sample) {
    if (column_ == bins_.size()) throw std::overflow_error("too many waveform samples");
    if (!(sample >= -1.0 && sample <= 1.0)) {
        throw std::invalid_argument("waveform sample outside normalized range");
    }
    auto& bin = bins_[column_];
    if (next_ == bin.start) {
        bin.minimum = bin.maximum = sample;
    } else if (sample < bin.minimum) {
        bin.minimum = sample;
        bin.minimum_index = next_;
    } else if (sample > bin.maximum) {
        bin.maximum = sample;
        bin.maximum_index = next_;
    }
    const long double x = sample;
    signal_.add(x);
    energy_.add(x * x);
    if (++next_ == bin.end) {
        const auto count = bin.end - bin.start;
        bin.dc_offset = static_cast<double>(signal_.value() / count);
        bin.rms = static_cast<double>(std::sqrt(energy_.value() / count));
        signal_ = energy_ = {};
        ++column_;
    }
}

const std::vector<EnvelopeBin>& Envelope::finish() {
    if (column_ != bins_.size()) throw std::underflow_error("too few waveform samples");
    return bins_;
}

}  // namespace sweepglass
