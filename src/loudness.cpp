#include "loudness.hpp"

#include <algorithm>
#include <cmath>
#include <stdexcept>

namespace sweepglass {
namespace {

// The first sample at or after t/10 s. The split avoids multiplying a
// whole-file sample count by ten and preserves fractional boundaries.
std::uint64_t boundary(std::uint64_t t, unsigned rate) {
    return (t / 10) * rate + ((t % 10) * rate + 9) / 10;
}

double level(long double power) {
    return static_cast<double>(-0.691L + 10 * std::log10(power));
}

std::optional<double> measure(long double power, std::optional<double>& maximum) {
    if (power <= 0) return std::nullopt;
    const double lufs = level(power);
    if (lufs < -240) return std::nullopt;
    if (!maximum || lufs > *maximum) maximum = lufs;
    return lufs;
}

}  // namespace

LoudnessPlan plan_loudness(std::uint64_t samples, unsigned rate) {
    LoudnessPlan plan;
    if (rate < 8000 || rate > 384000) return plan;
    plan.supported_rate = true;
    const auto ticks = (samples / rate) * 10 + (samples % rate) * 10 / rate;
    plan.history_rows = ticks;
    plan.unused_tail_samples = samples - boundary(ticks, rate);
    plan.momentary_blocks = ticks >= 4 ? ticks - 3 : 0;
    plan.short_term_blocks = ticks >= 30 ? ticks - 29 : 0;
    plan.summary_buffer_bytes = plan.momentary_blocks * sizeof(double);
    plan.summary_fits_limits = plan.momentary_blocks <= LoudnessMeter::max_blocks;
    return plan;
}

LoudnessMeter::LoudnessMeter(unsigned rate, std::uint64_t samples, bool integrated)
    : filter_(rate), rate_(rate), samples_(samples), next_end_(boundary(1, rate)),
      integrated_(integrated), plan_(plan_loudness(samples, rate)) {
    if (integrated_) {
        if (!plan_.summary_fits_limits) throw std::length_error("too many loudness blocks");
        eligible_.reserve(static_cast<std::size_t>(plan_.momentary_blocks));
    }
}

long double LoudnessMeter::power(unsigned length) const {
    // Re-sum the small ring. Removing a loud old block from a running
    // sum could otherwise erase the energy of a very quiet new window.
    long double energy = 0;
    std::uint64_t count = 0;
    for (unsigned i = 0; i < length; ++i) {
        const auto& slice = slices_[(ticks_ - 1 - i) % slices_.size()];
        energy += slice.energy;
        count += slice.samples;
    }
    return energy / count;
}

std::optional<LoudnessTick> LoudnessMeter::add(double sample) {
    if (consumed_ == samples_) throw std::logic_error("too many loudness samples");
    const long double filtered = filter_.filter(sample);
    return add_power(filtered * filtered);
}

std::optional<LoudnessTick> LoudnessMeter::add_power(long double weighted_power) {
    if (consumed_ == samples_) throw std::logic_error("too many loudness samples");
    if (!std::isfinite(weighted_power) || weighted_power < 0) throw std::invalid_argument("invalid weighted power");
    current_.energy += weighted_power;
    ++current_.samples;
    if (++consumed_ != next_end_) return std::nullopt;

    slices_[ticks_ % slices_.size()] = current_;
    current_ = {};
    ++ticks_;
    if (ticks_ < plan_.history_rows) next_end_ = boundary(ticks_ + 1, rate_);

    LoudnessTick row{ticks_, consumed_, {}, {}};
    if (ticks_ >= 4) {
        const auto mean = power(4);
        row.momentary_lufs = measure(mean, stats_.max_momentary_lufs);
        if (integrated_ && row.momentary_lufs && *row.momentary_lufs >= absolute_gate_lufs) {
            eligible_.push_back(static_cast<double>(mean));
        }
    }
    if (ticks_ >= 30) row.short_term_lufs = measure(power(30), stats_.max_short_term_lufs);
    return row;
}

LoudnessStats LoudnessMeter::result() const {
    if (consumed_ != samples_ || ticks_ != plan_.history_rows) {
        throw std::logic_error("incomplete loudness analysis");
    }
    auto stats = stats_;
    if (eligible_.empty()) return stats;

    // Average powers, never logarithmic readings. The second pass is over
    // the retained 400 ms energies, not a second traversal of the recording.
    long double sum = 0;
    for (const double p : eligible_) sum += p;
    stats.absolute_blocks = eligible_.size();
    const long double relative = (sum / stats.absolute_blocks) / 10;
    stats.relative_gate_lufs = level(relative);
    stats.effective_gate_lufs = std::max(absolute_gate_lufs, *stats.relative_gate_lufs);
    sum = 0;
    for (const double p : eligible_) {
        if (p < relative) continue;
        ++stats.integrated_blocks;
        sum += p;
    }
    if (stats.integrated_blocks) stats.integrated_lufs = level(sum / stats.integrated_blocks);
    return stats;
}

}  // namespace sweepglass
