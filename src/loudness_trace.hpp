#pragma once

#include "loudness.hpp"

#include <cstdint>
#include <optional>
#include <vector>

namespace sweepglass {

struct LoudnessPoint {
    std::uint64_t tick, end, run;  // One-based tick and run, original exclusive sample end.
    double lufs;
};

// One row per tenth, including rows with no readings. Only connect points
// with matching run IDs within the same series, even across display columns.
class LoudnessTrace {
public:
    LoudnessTrace(std::uint64_t history_rows, unsigned columns);
    void add(const LoudnessTick& row);
    std::vector<LoudnessPoint> momentary() const;
    std::vector<LoudnessPoint> short_term() const;

private:
    struct Series {
        std::uint64_t run = 0;
        bool present = false;
        LoudnessPoint first{}, minimum{}, maximum{}, last{};
        std::vector<LoudnessPoint> points;
        void add(const LoudnessTick& row, std::optional<double> level);
        void flush();
    };

    std::uint64_t rows_, width_, seen_ = 0, column_ = 0;
    Series momentary_, short_term_;
};

}  // namespace sweepglass
