#pragma once

#include "cue_table.hpp"

#include <cstddef>
#include <cstdint>
#include <vector>

namespace sweepglass {

// Complete RIFF chunk including tag and size. Omit it entirely for zero cues.
std::size_t cue_bytes(std::size_t count);

// Include markers on both boundaries. Express both stored offsets in sample
// frames from start, including a possible marker at the exact output EOF.
std::vector<unsigned char> encode_cues(const CueTable& table, std::uint64_t start,
                                       std::uint64_t end);

// Precondition: unique IDs, ordered by sample then ID. Samples are already
// output-relative. The source dwPosition is ignored in both overloads.
std::vector<unsigned char> encode_cues(const std::vector<Cue>& points);

}  // namespace sweepglass
