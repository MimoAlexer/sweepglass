#pragma once

#include "spectrum.hpp"

#include <cstddef>
#include <optional>
#include <vector>

namespace sweepglass {

// Filter a complete strongest-first list of eligible local maxima. Only the
// ranked list is cropped. Prominence always uses the full one-sided spectrum.
class PeakFilter {
public:
    PeakFilter(unsigned fft, unsigned rate, std::optional<double> minimum_db, double spacing_hz);
    std::vector<Peak> apply(const std::vector<double>& amplitudes,
                            const std::vector<Peak>& ranked, std::size_t limit);
    // Query the last valid frame, including peaks excluded from the result.
    double prominence_db(std::size_t bin) const;

private:
    struct Segment {
        double height, minimum;
    };
    void find_bases() const;

    std::size_t count_, distance_;
    std::optional<double> minimum_db_;
    std::vector<unsigned char> blocked_;
    std::vector<double> heights_;
    // A spacing-only filter can skip the sweeps until the first query.
    mutable std::vector<Segment> stack_;
    mutable std::vector<double> bases_;
    mutable bool ready_ = false;
};

}  // namespace sweepglass
