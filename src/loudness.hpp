#pragma once

#include "k_weighting.hpp"

#include <array>
#include <cstdint>
#include <optional>
#include <vector>

namespace sweepglass {

struct LoudnessPlan {
    bool supported_rate = false, summary_fits_limits = false;
    std::uint64_t history_rows = 0, momentary_blocks = 0, short_term_blocks = 0;
    std::uint64_t unused_tail_samples = 0, summary_buffer_bytes = 0;
    // Only the three-second windows ending on a whole second.
    std::uint64_t range_windows() const {
        return history_rows < 30 ? 0 : history_rows / 10 - 2;
    }
};

LoudnessPlan plan_loudness(std::uint64_t samples, unsigned rate);

struct LoudnessTick {
    std::uint64_t tick, end;  // One-based tenth number, selection-relative exclusive sample end.
    std::optional<double> momentary_lufs, short_term_lufs;
};

struct LoudnessStats {
    std::uint64_t absolute_blocks = 0, integrated_blocks = 0;
    std::optional<double> relative_gate_lufs, effective_gate_lufs, integrated_lufs;
    std::optional<double> max_momentary_lufs, max_short_term_lufs;
};

// The filter stays continuous over the selection. Completed tenths form
// 400 ms and 3 s sliding windows. Only the final gate needs stored blocks.
class LoudnessMeter {
public:
    static constexpr double absolute_gate_lufs = -70;
    static constexpr std::uint64_t max_blocks = 8388608;
    LoudnessMeter(unsigned rate, std::uint64_t samples, bool integrated);
    std::optional<LoudnessTick> add(double sample);
    std::optional<LoudnessTick> add_power(long double weighted_power);
    LoudnessStats result() const;
    const LoudnessPlan& plan() const { return plan_; }

private:
    struct Slice {
        std::uint64_t samples = 0;
        long double energy = 0;
    };
    long double power(unsigned length) const;

    KWeighting filter_;
    unsigned rate_;
    std::uint64_t samples_, consumed_ = 0, ticks_ = 0, next_end_;
    bool integrated_;
    LoudnessPlan plan_;
    LoudnessStats stats_;
    Slice current_;
    std::array<Slice, 30> slices_{};
    std::vector<double> eligible_;
};

}  // namespace sweepglass
