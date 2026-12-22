#pragma once

#include "routing.hpp"
#include "true_peak.hpp"

#include <algorithm>
#include <vector>

namespace sweepglass {

// The per-channel CSV and a multichannel gain plan can share the same
// interpolators. A pair-only request needs just two, even for a wide input.
class StoredPeaks {
public:
    StoredPeaks(unsigned channels, const Options& opts, const Routing& routes) {
        const bool table = !opts.true_peak_csv.empty();
        const bool program = opts.target_lufs && opts.loudness_mode == "program";
        const bool pair = opts.target_lufs && opts.loudness_mode == "pair";
        if (!table && !program && !pair) return;
        for (unsigned c = 0; c < channels; ++c) {
            // LFE does not contribute to program loudness but is still
            // scaled by a program gain, so its peak constrains that gain.
            const bool limit = program || (pair && routes.loudness_weights[c] > 0);
            if (limit || table) slots_.push_back({c, limit});
        }
        meters_.resize(slots_.size());
    }

    bool active() const { return !slots_.empty(); }

    void add(const double* frame) {
        for (std::size_t i = 0; i < slots_.size(); ++i) meters_[i].add(frame[slots_[i].index]);
    }

    void finish(std::uint64_t samples) {
        results_.reserve(meters_.size());
        for (std::size_t i = 0; i < meters_.size(); ++i) {
            const auto stats = meters_[i].finalize();
            if (stats.samples != samples) throw std::logic_error("incomplete peak measurements");
            if (slots_[i].limit) peak_ = std::max(peak_, stats.true_peak);
            results_.push_back(stats);
        }
    }

    double gain_peak() const { return peak_; }
    const std::vector<TruePeakStats>& results() const { return results_; }

private:
    struct Slot { unsigned index; bool limit; };
    std::vector<Slot> slots_;
    std::vector<TruePeakMeter> meters_;
    std::vector<TruePeakStats> results_;
    double peak_ = 0;
};

}  // namespace sweepglass
