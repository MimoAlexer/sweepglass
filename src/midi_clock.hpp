#pragma once

#include <array>
#include <cstdint>

namespace sweepglass {

// Constant-tempo Standard MIDI File clock. Tick positions are absolute,
// rounded half up using the same whole-microsecond tempo as the file.
class MidiClock {
public:
    static constexpr unsigned division = 960;
    MidiClock(unsigned rate, unsigned bpm = 120);
    unsigned tempo_us() const { return tempo_; }
    std::uint64_t tick(std::uint64_t sample) const;

private:
    unsigned tempo_;
    std::uint64_t denominator_;
};

struct MidiDelta {
    std::array<unsigned char, 4> bytes;
    unsigned size;
};

// A single canonical SMF variable-length quantity, most significant group first.
MidiDelta midi_delta(std::uint32_t ticks);

}  // namespace sweepglass
