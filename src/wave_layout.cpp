#include "wave_layout.hpp"
#include "channel.hpp"

#include <algorithm>
#include <cstring>
#include <limits>
#include <stdexcept>

namespace sweepglass {
namespace {

constexpr std::uint64_t sentinel = std::numeric_limits<std::uint32_t>::max();
constexpr std::uint64_t max_file = std::numeric_limits<std::int64_t>::max();
constexpr unsigned ds64_bytes = 36;

unsigned base_header(WaveEncoding encoding, std::uint32_t channel_mask) {
    if (channel_mask) return 80;  // 40-byte extensible fmt, fact, data header.
    return encoding == WaveEncoding::float64 ? 58 : 44;
}

}  // namespace

AudioPlan plan_wave(WaveEncoding encoding, std::uint64_t samples, unsigned rate,
                    unsigned channels, std::uint64_t trailing_bytes,
                    std::uint32_t channel_mask) {
    if (channel_mask) {
        if (encoding != WaveEncoding::float64 || channel_count(channel_mask) != channels) return {};
    } else if (channels != 1 && channels != 2) {
        return {};
    }
    const auto stride = sample_bytes(encoding) * channels;
    const auto base = base_header(encoding, channel_mask);
    const auto wide_header = base + ds64_bytes;
    if (!samples || !rate || rate > sentinel / stride || trailing_bytes > max_file - wide_header ||
        samples > (max_file - wide_header - trailing_bytes) / stride) {
        return {};
    }
    const auto data = samples * stride;
    const auto payload = data + trailing_bytes;
    // The RIFF size excludes its first eight bytes. It can overflow before
    // the data chunk itself, particularly when markers follow the audio.
    const bool wide = payload > sentinel - (base - 8);
    return {true, wide, data, payload + (wide ? wide_header : base)};
}

std::vector<unsigned char> wave_header(WaveEncoding encoding, std::uint64_t samples,
                                       unsigned rate, unsigned channels,
                                       std::uint64_t trailing_bytes, bool keep_rf64,
                                       std::uint32_t channel_mask) {
    const auto plan = plan_wave(encoding, samples, rate, channels, trailing_bytes, channel_mask);
    if (!plan.fits) throw std::invalid_argument("unsupported WAV size, channels or rate");
    // A shorter final marker list must not change the staged data offset.
    const bool wide = plan.rf64 || keep_rf64;
    const bool floating = encoding == WaveEncoding::float64;
    const auto size = base_header(encoding, channel_mask) + (wide ? ds64_bytes : 0);
    const auto riff_size = size - 8 + plan.data_bytes + trailing_bytes;
    const auto width = sample_bytes(encoding);
    std::vector<unsigned char> header(size);
    auto* p = header.data();
    std::memcpy(p, wide ? "RF64" : "RIFF", 4);
    put_little<4>(p + 4, wide ? sentinel : riff_size);
    std::memcpy(p + 8, "WAVE", 4);
    p += 12;
    if (wide) {
        std::memcpy(p, "ds64", 4);
        put_little<4>(p + 4, 28);
        put_little<8>(p + 8, riff_size);
        put_little<8>(p + 16, plan.data_bytes);
        put_little<8>(p + 24, samples);
        put_little<4>(p + 32, 0);  // No extra oversized chunks.
        p += ds64_bytes;
    }
    std::memcpy(p, "fmt ", 4);
    put_little<4>(p + 4, channel_mask ? 40 : (floating ? 18 : 16));
    put_little<2>(p + 8, channel_mask ? 0xfffe : (floating ? 3 : 1));
    put_little<2>(p + 10, channels);
    put_little<4>(p + 12, rate);
    put_little<4>(p + 16, std::uint64_t{rate} * width * channels);
    put_little<2>(p + 20, width * channels);
    put_little<2>(p + 22, 8 * width);
    p += 24;
    if (floating) {
        put_little<2>(p, channel_mask ? 22 : 0);  // WAVEFORMATEX cbSize.
        p += 2;
        if (channel_mask) {
            // KSDATAFORMAT_SUBTYPE_IEEE_FLOAT, first three fields little-endian.
            constexpr unsigned char subtype[] = {
                3, 0, 0, 0, 0, 0, 0x10, 0, 0x80, 0, 0, 0xaa, 0, 0x38, 0x9b, 0x71
            };
            put_little<2>(p, 64);  // Valid bits per sample.
            put_little<4>(p + 2, channel_mask);
            std::memcpy(p + 6, subtype, sizeof subtype);
            p += 22;
        }
        std::memcpy(p, "fact", 4);
        put_little<4>(p + 4, 4);
        put_little<4>(p + 8, std::min(samples, sentinel));
        p += 12;
    }
    std::memcpy(p, "data", 4);
    put_little<4>(p + 4, wide ? sentinel : plan.data_bytes);
    return header;
}

}  // namespace sweepglass
