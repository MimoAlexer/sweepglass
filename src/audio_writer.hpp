#pragma once

#include "output.hpp"
#include "audio_clip.hpp"
#include "detected_cues.hpp"

#include <algorithm>
#include <cstdint>
#include <stdexcept>
#include <vector>

namespace sweepglass {

// The audio length is fixed. For detected markers reserve the final container
// size class before streaming, then patch just the header on the staged file.
class AudioWriter {
public:
    AudioWriter(Output& out, AudioClip clip)
        : out_(out), clip_(clip), remaining_(clip.samples), bytes_(65536) {
        const auto header = clip_.header();
        out_.write(header.data(), header.size());
    }

    // Count complete sample frames. Stereo buffers alternate L and R values.
    void write(const double* data, std::size_t count) {
        if (count > remaining_) throw std::logic_error("too many samples for output WAV");
        const auto stride = clip_.bytes() * clip_.channels;
        while (count) {
            const auto n = std::min(count, bytes_.size() / stride);
            if (clip_.encoding == WaveEncoding::float64) encode_float64(data, n * clip_.channels, bytes_.data());
            else encode_pcm32(data, n * clip_.channels, bytes_.data());
            out_.write(bytes_.data(), n * stride);
            data += n * clip_.channels;
            count -= n;
            remaining_ -= n;
        }
    }

    void finish(const DetectedCues* found) const {
        if (remaining_) throw std::logic_error("incomplete output WAV");
        if (clip_.detecting() != (found != nullptr)) throw std::logic_error("missing cue detector");
        if (found) {
            const auto& points = found->points();
            if (points.size() > clip_.upper_bound) throw std::logic_error("unexpected cue count");
            const auto chunk = encode_cues(points);
            if (!chunk.empty()) out_.write(chunk.data(), chunk.size());
            if (points.size() != clip_.upper_bound) {
                const auto header = clip_.header(chunk.size(), clip_.plan().rf64);
                out_.patch(0, header.data(), header.size());
            }
        } else if (clip_.cues) {
            const auto chunk = encode_cues(*clip_.cues, clip_.start, clip_.start + clip_.samples);
            if (!chunk.empty()) out_.write(chunk.data(), chunk.size());
        }
    }

private:
    Output& out_;
    AudioClip clip_;
    std::uint64_t remaining_;
    std::vector<unsigned char> bytes_;
};

}  // namespace sweepglass
