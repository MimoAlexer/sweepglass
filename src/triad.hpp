#pragma once

#include <array>

namespace sweepglass {

struct TriadResult {
    unsigned root;  // C = 0, C# = 1, ..., B = 11
    bool minor;
    double coverage, margin, weakest;
    bool detected;
};

// Classify one frame of mean-square chroma powers. Scores are fractions
// of total power. A rejected nonsilent frame still reports the best match.
// Exact ties prefer lower roots, then major, and always fail the margin gate.
TriadResult classify_triad(const std::array<long double, 12>& power, double floor_db);

}  // namespace sweepglass
