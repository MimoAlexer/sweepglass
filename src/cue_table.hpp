#pragma once

#include <cstddef>
#include <cstdint>
#include <iosfwd>
#include <optional>
#include <vector>

namespace sweepglass {

struct Cue {
    std::uint32_t id, position, sample;  // Raw dwPosition, then PCM sample offset.
};

class CueTable {
public:
    static constexpr unsigned limit = 65536;

    // Read one RIFF cue payload, without the chunk header or following bytes.
    // Sample bounds are checked separately once the audio length is known.
    void read(std::istream& source, std::uint64_t size);
    void validate(std::uint64_t samples) const;
    const std::vector<Cue>& points() const { return points_; }  // Sample, then ID.
    std::optional<std::uint32_t> sample_for(std::uint32_t id) const;
    // Both endpoints are inclusive. A cue may mark the exact end of audio.
    std::size_t count(std::uint64_t start, std::uint64_t end) const;

private:
    bool seen_ = false;
    std::vector<Cue> points_;
    std::vector<std::uint32_t> by_id_;  // Indices into points_, ordered by ID.
};

}  // namespace sweepglass
