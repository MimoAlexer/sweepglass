#pragma once

#include "midi_clock.hpp"
#include "output.hpp"

#include <array>
#include <cstdint>

namespace sweepglass {

// Monophonic Standard MIDI File type 0. Times are always relative to the
// beginning of the selected audio. No running status or note list is kept.
class MidiWriter {
public:
    MidiWriter(Output& out, unsigned rate, unsigned bpm, std::uint64_t samples);
    void note(std::uint64_t first, std::uint64_t end, int semitone);
    void finish();
    std::uint64_t written() const { return written_; }
    std::uint64_t skipped() const { return skipped_; }

private:
    void event(std::uint64_t tick, const std::array<unsigned char, 3>& bytes);
    void append(const unsigned char* bytes, std::size_t count);
    Output& out_;
    MidiClock clock_;
    std::uint64_t end_tick_, last_tick_ = 0, bytes_ = 0;
    std::uint64_t written_ = 0, skipped_ = 0;
};

}  // namespace sweepglass
