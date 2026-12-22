#pragma once

#include "align.hpp"
#include "audio_writer.hpp"

namespace sweepglass {

// Keeps the source reader and all other outputs on the original timeline.
class AlignedWriter {
public:
    AlignedWriter(Output& out, AudioClip clip, int lag, bool invert_right)
        : alignment_(lag, invert_right), writer_(out, clip) {}

    void write(const double* left, const double* right, std::size_t count) {
        const auto& pairs = alignment_.push(left, right, count);
        writer_.write(pairs.data(), pairs.size() / 2);
    }
    void finish(const DetectedCues* found) const { writer_.finish(found); }
    std::uint64_t clipped() const { return alignment_.clipped(); }

private:
    StereoAligner alignment_;
    AudioWriter writer_;
};

}  // namespace sweepglass
