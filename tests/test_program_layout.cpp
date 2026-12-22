#include "wave_layout.hpp"

#include <algorithm>
#include <cstring>
#include <iostream>
#include <limits>
#include <stdexcept>

namespace {
using namespace sweepglass;
using Bytes = std::vector<unsigned char>;
using U32 = std::uint32_t;
using U64 = std::uint64_t;
constexpr auto floating = WaveEncoding::float64;
constexpr auto pcm = WaveEncoding::pcm32;
constexpr U64 max32 = std::numeric_limits<U32>::max();
constexpr U64 max_file = std::numeric_limits<std::int64_t>::max();

void check(bool ok, const char* message) {
    if (!ok) throw std::runtime_error(message);
}

U64 get(const Bytes& b, std::size_t offset, unsigned size = 4) {
    U64 value = 0;
    while (size) value = value * 256 + b.at(offset + --size);
    return value;
}

void invalid(WaveEncoding encoding, U64 n, unsigned rate, unsigned channels, U64 trailing, U32 mask) {
    const auto p = plan_wave(encoding, n, rate, channels, trailing, mask);
    check(!p.fits && !p.rf64 && !p.file_bytes && !p.data_bytes, "invalid plan was usable");
    try { wave_header(encoding, n, rate, channels, trailing, false, mask); }
    catch (const std::invalid_argument&) { return; }
    throw std::runtime_error("invalid header accepted");
}

void inspect(U64 n, unsigned rate, unsigned channels, U32 mask, U64 trailing, bool force) {
    const U64 stride = 8 * channels;
    const U64 data = n * stride;
    const bool rf64 = 72 + data + trailing > max32;
    const auto plan = plan_wave(floating, n, rate, channels, trailing, mask);
    check(plan.fits && plan.rf64 == rf64 && plan.data_bytes == data
          && plan.file_bytes == (rf64 ? 116 : 80) + data + trailing, "masked sizing");
    const auto h = wave_header(floating, n, rate, channels, trailing, force, mask);
    const bool wide = force || rf64;
    const U64 riff_size = (wide ? 108 : 72) + data + trailing;
    check(h.size() == (wide ? 116 : 80), "extensible header size");
    check(!std::memcmp(h.data(), wide ? "RF64" : "RIFF", 4) &&
          get(h, 4) == (wide ? max32 : riff_size) && !std::memcmp(h.data() + 8, "WAVE", 4),
          "container tag or length");
    if (wide) {
        check(!std::memcmp(h.data() + 12, "ds64", 4) && get(h, 16) == 28 && get(h, 20, 8) == riff_size
              && get(h, 28, 8) == data && get(h, 36, 8) == n && !get(h, 44), "ds64 fields");
    }
    const unsigned shift = wide ? 36 : 0;
    check(!std::memcmp(h.data() + shift + 12, "fmt ", 4) && get(h, shift + 16) == 40
          && get(h, shift + 20, 2) == 0xfffe && get(h, shift + 22, 2) == channels,
          "extensible format and channel count");
    check(get(h, shift + 24) == rate && get(h, shift + 28) == rate * stride
          && get(h, shift + 32, 2) == stride && get(h, shift + 34, 2) == 64
          && get(h, shift + 36, 2) == 22 && get(h, shift + 38, 2) == 64
          && get(h, shift + 40) == mask, "frame geometry or speaker mask");
    // GUID 00000003-0000-0010-8000-00AA00389B71
    check(get(h, shift + 44) == 3 && get(h, shift + 48, 2) == 0 && get(h, shift + 50, 2) == 0x10
          && get(h, shift + 52, 8) == 0x719b3800aa000080ULL, "IEEE float subtype GUID");
    check(!std::memcmp(h.data() + shift + 60, "fact", 4) && get(h, shift + 64) == 4
          && get(h, shift + 68) == std::min(n, max32), "fact count must be frames");
    check(!std::memcmp(h.data() + shift + 72, "data", 4)
          && get(h, shift + 76) == (wide ? max32 : data), "data excludes trailing cues");
}

void masked(unsigned channels, U32 mask) {
    const auto stride = 8 * channels;
    const auto max_rate = static_cast<unsigned>(max32 / stride);
    inspect(37, 48000, channels, mask, 36, false);
    inspect(37, max_rate, channels, mask, 60, true);
    inspect(max32 + 1, 1, channels, mask, 0, false);
    invalid(floating, 1, max_rate + 1, channels, 0, mask);
    invalid(floating, 0, 1, channels, 0, mask);
    invalid(floating, 1, 0, channels, 0, mask);
    invalid(floating, 1, 1, channels + 1, 0, mask);
    invalid(floating, 1, 1, channels - 1, 0, mask);
    invalid(pcm, 1, 1, channels, 0, mask);
    // Only allocate headers. All large frame counts and cue sizes are synthetic.
    for (const U64 trailing : {0u, 36u, 60u, 1572876u}) {
        const auto last = (max32 - 72 - trailing) / stride;
        inspect(last, 48000, channels, mask, trailing, false);
        inspect(last + 1, 48000, channels, mask, trailing, false);
        const auto cap = (max_file - 116 - trailing) / stride;
        inspect(cap, 1, channels, mask, trailing, false);
        invalid(floating, cap + 1, 1, channels, trailing, mask);
    }
    // Reserve RF64 for the worst-case cue count, then keep its data offset
    // when patching a final header with no detected cues.
    const auto last_plain = (max32 - 72) / stride;
    check(plan_wave(floating, last_plain, 1, channels, 1572876, mask).rf64, "metadata forces RF64");
    inspect(last_plain, 1, channels, mask, 0, true);
}

void legacy() {
    for (auto encoding : {pcm, floating}) {
        for (auto c : {1u, 2u}) {
            for (bool wide : {false, true}) {
                const auto h = wave_header(encoding, 3, 44100, c, 36, wide);
                check(h == wave_header(encoding, 3, 44100, c, 36, wide, 0), "default mask");
                const unsigned shift = wide ? 36 : 0;
                check(h.size() == shift + (encoding == pcm ? 44u : 58u)
                      && get(h, shift + 16) == (encoding == pcm ? 16 : 18)
                      && get(h, shift + 20, 2) == (encoding == pcm ? 1 : 3), "legacy fmt layout");
            }
        }
        for (auto c : {0u, 3u, 32u, 33u, 65535u}) invalid(encoding, 1, 1, c, 0, 0);
    }
    invalid(floating, 1, 1, 1, std::numeric_limits<U64>::max(), 1);
    invalid(floating, std::numeric_limits<U64>::max(), 1, 1, 0, 1);
}
}  // namespace

int main() {
    masked(1, 0x4);
    masked(1, 0x80000000u);
    masked(2, 0x3);
    masked(2, 0x80000001u);
    masked(6, 0x3f);
    masked(6, 0x60f);
    masked(8, 0x63f);
    masked(32, 0xffffffffu);
    legacy();
    std::cout << "extensible binary64 WAV layout tests passed\n";
}
