#include "midi_writer.hpp"

#include <limits>
#include <stdexcept>

namespace sweepglass {
namespace {

constexpr std::uint64_t max_track = std::numeric_limits<std::uint32_t>::max();
constexpr std::uint32_t max_delta = 0x0fffffff;

[[noreturn]] void track_too_long() {
    throw std::runtime_error("MIDI track exceeds the 32-bit size field. Select a shorter interval.");
}

}  // namespace

MidiWriter::MidiWriter(Output& out, unsigned rate, unsigned bpm, std::uint64_t samples)
    : out_(out), clock_(rate, bpm), end_tick_(clock_.tick(samples)) {
    // Each complete span of max_delta ticks needs at least seven bytes.
    if (end_tick_ / max_delta > max_track / 7) track_too_long();
    constexpr unsigned char header[] = {
        'M', 'T', 'h', 'd', 0, 0, 0, 6, 0, 0, 0, 1,
        static_cast<unsigned char>(MidiClock::division >> 8),
        static_cast<unsigned char>(MidiClock::division & 255),
        'M', 'T', 'r', 'k', 0, 0, 0, 0
    };
    out_.write(header, sizeof header);
    const auto tempo = clock_.tempo_us();
    const unsigned char initial[] = {
        0, 0xff, 0x51, 3,
        static_cast<unsigned char>(tempo >> 16),
        static_cast<unsigned char>(tempo >> 8),
        static_cast<unsigned char>(tempo)
    };
    append(initial, sizeof initial);
}

void MidiWriter::append(const unsigned char* bytes, std::size_t count) {
    if (count > max_track - bytes_) track_too_long();
    out_.write(bytes, count);
    bytes_ += count;
}

void MidiWriter::event(std::uint64_t tick, const std::array<unsigned char, 3>& bytes) {
    if (tick < last_tick_ || tick > end_tick_) throw std::logic_error("MIDI times out of order");
    auto delta = tick - last_tick_;
    // An empty text event extends unusually long waits without changing
    // playback. Each wait has a canonical four-byte variable-length delta.
    constexpr unsigned char wait[] = {0xff, 0xff, 0xff, 0x7f, 0xff, 0x01, 0};
    while (delta > max_delta) {
        append(wait, sizeof wait);
        delta -= max_delta;
    }
    const auto elapsed = midi_delta(static_cast<std::uint32_t>(delta));
    append(elapsed.bytes.data(), elapsed.size);
    append(bytes.data(), bytes.size());
    last_tick_ = tick;
}

void MidiWriter::note(std::uint64_t first, std::uint64_t end, int semitone) {
    const auto on = clock_.tick(first), off = clock_.tick(end);
    if (semitone < 0 || semitone > 127 || on == off) {
        ++skipped_;
        return;
    }
    const auto key = static_cast<unsigned char>(semitone);
    event(on, {0x90, key, 96});
    event(off, {0x80, key, 0});
    ++written_;
}

void MidiWriter::finish() {
    event(end_tick_, {0xff, 0x2f, 0});
    const unsigned char length[] = {
        static_cast<unsigned char>(bytes_ >> 24), static_cast<unsigned char>(bytes_ >> 16),
        static_cast<unsigned char>(bytes_ >> 8), static_cast<unsigned char>(bytes_)
    };
    out_.patch(18, length, sizeof length);
}

}  // namespace sweepglass
