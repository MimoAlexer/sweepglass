#include "midi_clock.hpp"

#include <initializer_list>
#include <limits>
#include <stdexcept>

namespace sweepglass {

MidiClock::MidiClock(unsigned rate, unsigned bpm) {
    if (!rate || bpm < 20 || bpm > 300) {
        throw std::invalid_argument("MIDI clock needs a positive rate and 20..300 BPM");
    }
    tempo_ = (60000000u + bpm / 2) / bpm;
    denominator_ = std::uint64_t{rate} * tempo_;
}

std::uint64_t MidiClock::tick(std::uint64_t sample) const {
    constexpr auto limit = std::numeric_limits<std::uint64_t>::max();
    constexpr auto scale = std::uint64_t{division} * 1000000;
    const auto half = denominator_ / 2;
    if (sample <= (limit - half) / scale) {
        return (sample * scale + half) / denominator_;
    }

    // Preserve the exact quotient and remainder after each factor of
    // 960 * 1000 * 1000. Even at 20 BPM and the maximum WAV rate, each
    // remainder times 1000 fits in uint64_t. Round only the final result.
    static_assert(std::numeric_limits<unsigned>::max() <= limit / 3000000 / 1000);
    auto whole = sample / denominator_;
    auto remainder = sample % denominator_;
    for (const auto factor : {division, 1000u, 1000u}) {
        const auto product = remainder * factor;
        const auto extra = product / denominator_;
        if (whole > (limit - extra) / factor) {
            throw std::overflow_error("MIDI tick exceeds 64 bits");
        }
        whole = whole * factor + extra;
        remainder = product % denominator_;
    }
    if (remainder >= denominator_ - half) {
        if (whole == limit) throw std::overflow_error("MIDI tick exceeds 64 bits");
        ++whole;
    }
    return whole;
}

MidiDelta midi_delta(std::uint32_t ticks) {
    if (ticks > 0x0fffffffu) throw std::invalid_argument("MIDI delta exceeds 28 bits");
    MidiDelta result{};
    result.size = 1;
    for (auto value = ticks; value >= 128; value >>= 7) ++result.size;
    for (unsigned i = result.size; i > 0; --i) {
        const auto continuation = i == result.size ? 0u : 0x80u;
        result.bytes[i - 1] = static_cast<unsigned char>((ticks & 0x7fu) | continuation);
        ticks >>= 7;
    }
    return result;
}

}  // namespace sweepglass
