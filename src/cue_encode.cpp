#include "cue_encode.hpp"

#include <algorithm>
#include <cstring>
#include <stdexcept>

namespace sweepglass {
namespace {

void put32(unsigned char* dst, std::uint32_t value) {
    for (unsigned i = 0; i < 4; ++i) dst[i] = static_cast<unsigned char>(value >> (8 * i));
}

std::vector<unsigned char> encode(std::vector<Cue>::const_iterator first,
                                  std::size_t count, std::uint64_t origin) {
    if (!count) return {};
    std::vector<unsigned char> chunk(cue_bytes(count));
    auto* p = chunk.data();
    std::memcpy(p, "cue ", 4);
    put32(p + 4, static_cast<std::uint32_t>(chunk.size() - 8));
    put32(p + 8, static_cast<std::uint32_t>(count));
    p += 12;
    for (std::size_t i = 0; i < count; ++i, ++first, p += 24) {
        // Each selected sample is at least origin and is itself a uint32.
        const auto offset = static_cast<std::uint32_t>(first->sample - origin);
        put32(p, first->id);
        put32(p + 4, offset);
        std::memcpy(p + 8, "data", 4);
        // dwChunkStart and dwBlockStart remain zero for direct PCM.
        put32(p + 20, offset);
    }
    return chunk;
}

}  // namespace

std::size_t cue_bytes(std::size_t count) {
    if (count > CueTable::limit) throw std::invalid_argument("cue table exceeds 65536 points");
    return count ? 12 + 24 * count : 0;
}

std::vector<unsigned char> encode_cues(const CueTable& table, std::uint64_t start,
                                       std::uint64_t end) {
    const auto count = table.count(start, end);
    if (!count) return {};
    const auto& points = table.points();
    const auto first = std::lower_bound(points.begin(), points.end(), start,
        [](const Cue& cue, auto sample) { return cue.sample < sample; });
    return encode(first, count, start);
}

std::vector<unsigned char> encode_cues(const std::vector<Cue>& points) {
    return encode(points.begin(), points.size(), 0);
}

}  // namespace sweepglass
