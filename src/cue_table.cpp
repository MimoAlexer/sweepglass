#include "cue_table.hpp"

#include <algorithm>
#include <array>
#include <cstring>
#include <istream>
#include <numeric>
#include <stdexcept>
#include <string>
#include <utility>

namespace sweepglass {
namespace {

using Byte = unsigned char;

[[noreturn]] void invalid(const char* message) {
    throw std::runtime_error(std::string("invalid WAV: ") + message);
}

void read_exact(std::istream& source, Byte* data, std::streamsize size) {
    try {
        source.read(reinterpret_cast<char*>(data), size);
    } catch (const std::ios_base::failure&) {
        invalid("truncated or unreadable cue chunk");
    }
    if (!source) invalid("truncated or unreadable cue chunk");
}

std::uint32_t u32(const Byte* p) {
    return std::uint32_t{p[0]} | (std::uint32_t{p[1]} << 8) |
           (std::uint32_t{p[2]} << 16) | (std::uint32_t{p[3]} << 24);
}

}  // namespace

void CueTable::read(std::istream& source, std::uint64_t size) {
    if (seen_) invalid("duplicate cue chunk");
    // Check the declared size and the stored count before allocating.
    if (size < 4 || (size - 4) % 24) invalid("inconsistent cue chunk length");
    const auto entries = (size - 4) / 24;
    if (entries > limit) invalid("cue table exceeds 65536 points");
    std::array<Byte, 24> bytes{};
    auto* p = bytes.data();
    read_exact(source, p, 4);
    if (u32(p) != entries) invalid("cue count disagrees with chunk length");

    std::vector<Cue> points;
    points.reserve(static_cast<std::size_t>(entries));
    for (std::uint32_t i = 0; i < entries; ++i) {
        read_exact(source, p, 24);
        if (std::memcmp(p + 8, "data", 4) || u32(p + 12) || u32(p + 16)) {
            invalid("cue must directly reference the PCM data chunk");
        }
        points.push_back({u32(p), u32(p + 4), u32(p + 20)});
    }
    std::sort(points.begin(), points.end(), [](const Cue& a, const Cue& b) {
        return a.sample != b.sample ? a.sample < b.sample : a.id < b.id;
    });

    // A second, compact index supports ID lookups without changing display
    // order. Duplicate IDs may occur at entirely different sample positions.
    std::vector<std::uint32_t> ids(points.size());
    std::iota(ids.begin(), ids.end(), 0u);
    std::sort(ids.begin(), ids.end(), [&](auto a, auto b) { return points[a].id < points[b].id; });
    for (std::size_t i = 1; i < ids.size(); ++i) {
        if (points[ids[i - 1]].id == points[ids[i]].id) invalid("duplicate cue ID");
    }
    points_ = std::move(points);
    by_id_ = std::move(ids);
    seen_ = true;
}

void CueTable::validate(std::uint64_t samples) const {
    if (!points_.empty() && points_.back().sample > samples) invalid("cue sample exceeds audio length");
}

std::optional<std::uint32_t> CueTable::sample_for(std::uint32_t id) const {
    const auto it = std::lower_bound(by_id_.begin(), by_id_.end(), id,
        [&](auto index, auto key) { return points_[index].id < key; });
    if (it == by_id_.end() || points_[*it].id != id) return std::nullopt;
    return points_[*it].sample;
}

std::size_t CueTable::count(std::uint64_t start, std::uint64_t end) const {
    if (start > end) return 0;
    const auto first = std::lower_bound(points_.begin(), points_.end(), start,
        [](const Cue& cue, auto value) { return cue.sample < value; });
    const auto past = std::upper_bound(first, points_.end(), end,
        [](auto value, const Cue& cue) { return value < cue.sample; });
    return static_cast<std::size_t>(past - first);
}

}  // namespace sweepglass
