#pragma once

#include "flux.hpp"

#include <cstddef>
#include <cstdint>
#include <optional>
#include <vector>

namespace sweepglass {

struct Onset {
    std::uint64_t frame;
    Flux flux;
};

// Flux begins at frame 1. An onset is the first highest rise within its
// clipped +/-radius neighborhood. Decisions lag the input by radius frames.
class OnsetPicker {
public:
    explicit OnsetPicker(double threshold_db, unsigned radius = 2);
    std::optional<Onset> update(const Flux& flux);
    std::optional<Onset> finish();  // Drain the final candidate once, then return empty.

private:
    struct Neighbor {
        std::uint64_t frame;
        double rise;
    };
    std::optional<Onset> take();
    Neighbor& neighbor(std::size_t offset);

    double threshold_;
    unsigned radius_;
    std::uint64_t frame_ = 0;
    bool finished_ = false;
    std::optional<Onset> pending_;
    std::vector<Neighbor> recent_;
    std::size_t head_ = 0, count_ = 0;
};

}  // namespace sweepglass
