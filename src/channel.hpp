#pragma once

#include <array>
#include <cstdint>
#include <string>
#include <string_view>

namespace sweepglass {

// WAVE_FORMAT_EXTENSIBLE interleaves speakers in ascending set-bit order.
inline constexpr std::array<std::string_view, 18> speakers{
    "FL", "FR", "FC", "LFE", "BL", "BR", "FLC", "FRC", "BC", "SL", "SR",
    "TC", "TFL", "TFC", "TFR", "TBL", "TBC", "TBR"
};

inline unsigned channel_count(std::uint32_t mask) {
    unsigned count = 0;
    while (mask) {
        mask &= mask - 1;
        ++count;
    }
    return count;
}

inline std::string_view speaker_name(std::uint32_t mask, unsigned channel) {
    if (!mask || !channel) return {};
    for (unsigned bit = 0; bit < speakers.size(); ++bit) {
        if ((mask & (std::uint32_t{1} << bit)) && --channel == 0) return speakers[bit];
    }
    return {};
}

enum class ChannelMode { mix, number, mid, side, speaker };

struct Channel {
    ChannelMode mode = ChannelMode::mix;
    unsigned index = 0;  // One-based channel number, or zero-based speaker bit.
    bool requires_pair() const {
        return mode == ChannelMode::mid || mode == ChannelMode::side;
    }
    std::string label() const {
        if (mode == ChannelMode::speaker) return std::string(speakers.at(index));
        if (mode == ChannelMode::number) return std::to_string(index);
        if (mode == ChannelMode::side) return "side";
        if (mode == ChannelMode::mid) return "mid";
        return "mix";
    }
};

}  // namespace sweepglass
