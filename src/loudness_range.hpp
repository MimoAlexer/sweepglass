#pragma once

#include <cstdint>
#include <optional>
#include <vector>

namespace sweepglass {

struct LoudnessRangeStats {
    std::uint64_t windows = 0, absolute_windows = 0, gated_windows = 0;
    std::optional<double> relative_gate_lufs, effective_gate_lufs;
    std::optional<double> low_lufs, high_lufs, range_lu;
};

// Submit one short-term reading per complete 3-second window at 1-second
// intervals, including nullopt for silence. Call finalize exactly once.
class LoudnessRange {
public:
    static constexpr double absolute_gate_lufs = -70;
    // At most 8388608 complete 400 ms blocks on the 100 ms grid.
    static constexpr std::uint64_t max_windows = (8388608 + 3) / 10 - 2;

    explicit LoudnessRange(std::uint64_t expected_windows);
    void add(std::optional<double> short_term_lufs);
    LoudnessRangeStats finalize();

private:
    std::uint64_t expected_, seen_ = 0;
    bool finished_ = false;
    std::vector<double> levels_;
};

}  // namespace sweepglass
