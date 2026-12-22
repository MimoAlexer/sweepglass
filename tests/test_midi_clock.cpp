#include "midi_clock.hpp"

#include <array>
#include <cstdint>
#include <initializer_list>
#include <iostream>
#include <limits>
#include <optional>
#include <random>
#include <stdexcept>

namespace {
using sweepglass::MidiClock;
using sweepglass::midi_delta;
using U64 = std::uint64_t;
constexpr U64 largest = std::numeric_limits<U64>::max();
constexpr unsigned max_rate = std::numeric_limits<std::uint32_t>::max();

void check(bool ok, const char* what) {
    if (!ok) throw std::runtime_error(what);
}

template<class Error, class Op> void reject(Op op) {
    try { op(); } catch (const Error&) { return; }
    throw std::runtime_error("MIDI range error missed");
}

// Independent 96-bit oracle. Form sample*960000000 + floor(den/2) as
// six base-65536 digits, then perform binary long division, one bit at a time.
std::optional<U64> reference(U64 sample, U64 den) {
    std::array<std::uint16_t, 6> words{};
    U64 carry = den / 2;
    for (auto& word : words) {
        const U64 part = (sample & 65535u) * 960000000u + carry;
        word = static_cast<std::uint16_t>(part & 65535u);
        carry = part >> 16;
        sample >>= 16;
    }
    check(!carry, "oracle numerator too wide");
    U64 remainder = 0, result = 0;
    for (unsigned i = 96; i > 0; --i) {
        const unsigned bit = i - 1;
        remainder = 2 * remainder + ((words[bit / 16] >> (bit % 16)) & 1u);
        if (remainder >= den) {
            if (bit >= 64) return std::nullopt;
            result |= U64{1} << bit;
            remainder -= den;
        }
    }
    return result;
}

void compare(unsigned rate, unsigned bpm, U64 sample) {
    const MidiClock clock(rate, bpm);
    const unsigned tempo = (120000000u + bpm) / (2 * bpm);
    check(clock.tempo_us() == tempo, "rounded tempo");
    const auto want = reference(sample, U64{rate} * tempo);
    if (!want) reject<std::overflow_error>([&] { clock.tick(sample); });
    else check(clock.tick(sample) == *want, "exact clock conversion");
}

void clocks() {
    static_assert(MidiClock::division == 960);
    reject<std::invalid_argument>([] { MidiClock invalid(0); });
    for (unsigned bad : {0u, 19u, 301u, max_rate}) {
        reject<std::invalid_argument>([&] { MidiClock invalid(48000, bad); });
    }
    const MidiClock normal(96000);
    check(normal.tempo_us() == 500000 && normal.tick(96000) == 1920, "default tempo");
    for (U64 before : {U64{0}, U64{1}, largest / 50 - 1}) {
        const U64 half = before * 50 + 25;
        check(normal.tick(half - 1) == before && normal.tick(half) == before + 1 &&
              normal.tick(half + 1) == before + 1, "round half up");
    }
    check(MidiClock(1920).tick(largest) == largest, "UINT64_MAX is representable");
    // Independent integer fixtures generated with arbitrary-precision divmod.
    check(MidiClock(44100, 137).tick(largest) == 916899815858719898ULL, "odd BPM");
    check(MidiClock(48000, 121).tick(largest) == 744018330431064381ULL, "rounded tempo drift");
    check(MidiClock(max_rate, 20).tick(largest) == 1374389535040ULL, "largest divisor");
    check(MidiClock(max_rate, 300).tick(largest) == 20615843025600ULL, "largest rate");
    check(MidiClock(88201, 123).tick(largest - 33) == 411596050626008574ULL, "odd divisor");
    check(MidiClock(1, 300).tick(3843071682022823ULL) == 18446744073709550400ULL,
          "largest valid sample at 1 Hz");
    reject<std::overflow_error>([] { MidiClock(1, 300).tick(3843071682022824ULL); });
    // Unrounded quotient = UINT64_MAX with remainder 195/387 tick.
    reject<std::overflow_error>([] { MidiClock(129, 20).tick(7436343704714162995ULL); });
    compare(129, 20, 7436343704714162994ULL);

    for (unsigned bpm = 20; bpm <= 300; ++bpm) {
        for (unsigned rate : {1u, 1920u, 44100u, 48000u, 96001u, max_rate}) {
            const U64 den = U64{rate} * ((60000000u + bpm / 2) / bpm);
            const U64 split = (largest - den / 2) / 960000000u;
            for (U64 sample : {U64{0}, U64{1}, split - 1, split, split + 1, largest}) {
                compare(rate, bpm, sample);
            }
        }
    }
    std::mt19937_64 gen(20261219);
    for (unsigned i = 0; i < 24000; ++i) {
        const auto bpm = static_cast<unsigned>(20 + gen() % 281);
        const auto rate = static_cast<unsigned>(1 + gen() % (i % 2 ? max_rate : 5000u));
        const U64 sample = i % 3 ? gen() : gen() % 20000000000ULL;
        compare(rate, bpm, sample);
    }
}

void known(std::uint32_t ticks, std::initializer_list<unsigned> bytes) {
    const auto got = midi_delta(ticks);
    check(got.size == bytes.size(), "VLQ byte count");
    unsigned i = 0;
    for (const auto value : bytes) check(got.bytes[i++] == value, "VLQ byte");
}

void round_trip(std::uint32_t ticks) {
    const auto encoded = midi_delta(ticks);
    check(encoded.size >= 1 && encoded.size <= 4, "VLQ bounds");
    if (encoded.size > 1) check(encoded.bytes[0] != 0x80, "redundant zero group");
    std::uint32_t value = 0;
    for (unsigned i = 0; i < encoded.size; ++i) {
        const unsigned byte = encoded.bytes[i];
        check((byte >= 128) == (i + 1 < encoded.size), "VLQ continuation");
        value = value * 128 + byte % 128;
    }
    check(value == ticks, "VLQ round trip");
}

void deltas() {
    known(0, {0});
    known(127, {127});
    known(128, {0x81, 0});
    known(960, {0x87, 0x40});
    known(16383, {0xff, 0x7f});
    known(16384, {0x81, 0x80, 0});
    known(0x1fffff, {0xff, 0xff, 0x7f});
    known(0x200000, {0x81, 0x80, 0x80, 0});
    known(0xfffffff, {0xff, 0xff, 0xff, 0x7f});
    reject<std::invalid_argument>([] { midi_delta(0x10000000); });
    reject<std::invalid_argument>([] { midi_delta(0xffffffff); });
    // Exhaust all one-, two- and three-byte quantities, then sample four-byte values.
    for (std::uint32_t n = 0; n < 0x200000; ++n) round_trip(n);
    std::mt19937 gen(8237);
    for (unsigned i = 0; i < 100000; ++i) {
        round_trip(static_cast<std::uint32_t>(0x200000 + gen() % 0xfe00000));
    }
}
}  // namespace

int main() {
    clocks();
    deltas();
    std::cout << "MIDI clock and delta tests passed\n";
}
