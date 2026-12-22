#include "wav.hpp"
#include "interrupt.hpp"
#include "float_sample.hpp"

#include <algorithm>
#include <array>
#include <cstring>
#include <map>
#include <utility>
#include <stdexcept>
#include <string>

namespace sweepglass {
namespace {

using Byte = unsigned char;

std::uint32_t u16(const Byte* p) {
    return p[0] | (std::uint32_t(p[1]) << 8);
}
std::uint32_t u32(const Byte* p) {
    return u16(p) | (u16(p + 2) << 16);
}

[[noreturn]] void invalid(const std::string& message) {
    throw std::runtime_error("invalid WAV: " + message);
}

void read_exact(std::ifstream& file, Byte* data, std::size_t size) {
    if (!file.read(reinterpret_cast<char*>(data), static_cast<std::streamsize>(size))) {
        invalid("truncated or unreadable file");
    }
}

std::uint64_t u64(const Byte* p) {
    return std::uint64_t(u32(p)) | (std::uint64_t(u32(p + 4)) << 32);
}

// RF64 uses a leading ds64 chunk for byte counts that no longer fit in u32.
// Other optional oversized chunks have one table entry per occurrence.
struct WideSizes {
    std::uint64_t audio_bytes = 0, samples = 0;
    std::map<std::uint32_t, std::vector<std::uint64_t>> extra;

    std::uint64_t read(std::ifstream& file, std::uint64_t length) {
        if (length < 48) invalid("truncated RF64 header");
        std::array<Byte, 36> header{};
        auto* p = header.data();
        read_exact(file, p, header.size());
        if (std::memcmp(p, "ds64", 4)) invalid("RF64 requires a leading ds64 chunk");
        const auto size = u32(p + 4);
        const auto count = u32(p + 32);
        if (size != 28 + 12 * std::uint64_t(count) || size > length - 20) {
            invalid("inconsistent RF64 ds64 table length");
        }
        if (u64(p + 8) != length - 8) invalid("RF64 size disagrees with file length");
        audio_bytes = u64(p + 16);
        samples = u64(p + 24);
        // Bound metadata independently of audio length, before allocating.
        if (count > 65536) invalid("RF64 table exceeds 65536 extra entries");
        for (std::uint32_t i = 0; i < count; ++i) {
            check_interrupted();
            read_exact(file, p, 12);
            extra[u32(p)].push_back(u64(p + 4));
        }
        for (auto& item : extra) std::reverse(item.second.begin(), item.second.end());
        return 20 + std::uint64_t(size);
    }

    std::uint64_t take(std::uint32_t tag) {
        const auto it = extra.find(tag);
        if (it == extra.end()) invalid("missing RF64 size table entry");
        const auto size = it->second.back();
        it->second.pop_back();
        if (it->second.empty()) extra.erase(it);
        return size;
    }
};

void parse_format(const Byte* fmt, std::uint64_t size, WaveInfo& info, bool allow_float) {
    if (size < 16) invalid("fmt chunk shorter than 16 bytes");
    const auto format = u16(fmt);
    info.channels = u16(fmt + 2);
    info.rate = u32(fmt + 4);
    const auto byte_rate = u32(fmt + 8);
    const auto align = u16(fmt + 12);
    info.bits = info.valid_bits = u16(fmt + 14);
    if (size == 17 || (size >= 18 && u16(fmt + 16) > size - 18)) {
        invalid("truncated fmt extension");
    }
    auto encoding = format;
    if (format == 0xfffe) {
        // WAVE_FORMAT_EXTENSIBLE uses a full GUID. Accept the standard
        // waveform subtype suffix only, preserving the full 32-bit prefix.
        constexpr Byte wave_suffix[] = {0, 0, 0x10, 0, 0x80, 0, 0, 0xaa, 0, 0x38, 0x9b, 0x71};
        if (size < 40 || u16(fmt + 16) < 22) invalid("truncated extensible format");
        if (std::memcmp(fmt + 28, wave_suffix, sizeof wave_suffix) != 0) {
            invalid("unsupported extensible subformat GUID");
        }
        encoding = u32(fmt + 24);
        info.valid_bits = u16(fmt + 18);
        info.channel_mask = u32(fmt + 20);
        if (info.valid_bits == 0 || info.valid_bits > info.bits) {
            invalid("valid bit count outside PCM container width");
        }
        if (info.channel_mask && channel_count(info.channel_mask) != info.channels) {
            invalid("speaker mask does not match channel count");
        }
    }
    info.ieee_float = encoding == 3;
    if (info.ieee_float) {
        if (!allow_float) invalid("IEEE float WAV requires --allow-float");
        if ((info.bits != 32 && info.bits != 64) || info.valid_bits != info.bits) {
            invalid("IEEE float WAV requires exactly 32 or 64 valid bits in a matching container");
        }
    } else if (encoding != 1) {
        invalid("unsupported WAV encoding, expected integer PCM");
    }
    if (!info.rate || !info.channels) invalid("sample rate and channel count must be positive");
    if (!info.ieee_float && info.bits != 8 && info.bits != 16 && info.bits != 24 && info.bits != 32) {
        invalid("expected 8, 16, 24 or 32 bits per sample");
    }
    if (align != info.channels * (info.bits / 8)) invalid("inconsistent block alignment");
    if (byte_rate != std::uint64_t(info.rate) * align) invalid("inconsistent byte rate");
}

std::uint32_t pcm_word(const Byte* data, unsigned bytes) {
    if (bytes == 1) return data[0];
    std::uint32_t value = u16(data);
    if (bytes >= 3) value |= std::uint32_t(data[2]) << 16;
    if (bytes == 4) value |= std::uint32_t(data[3]) << 24;
    return value;
}

// Reduced-precision words are left aligned. The container's normalizer
// therefore preserves exactly the same scale after the padding check.
double decode(const Byte* data, unsigned bytes) {
    if (bytes == 1) return (int(data[0]) - 128) / 128.0;
    const auto value = pcm_word(data, bytes);
    const auto sign = std::uint32_t{1} << (bytes * 8 - 1);
    const auto sample = std::int64_t(value ^ sign) - sign;
    return static_cast<double>(sample) / sign;
}

}  // namespace

WaveReader::WaveReader(const std::filesystem::path& path, bool read_cues, bool allow_float)
    : stream_(path, std::ios::binary | std::ios::ate) {
    if (!stream_) throw std::runtime_error("cannot open WAV file: " + path.string());
    const auto length = stream_.tellg();
    if (length < 12) invalid("missing RIFF/WAVE header");
    stream_.seekg(0);
    std::array<Byte, 40> block{};
    auto* p = block.data();
    read_exact(stream_, p, 12);
    info_.rf64 = std::memcmp(p, "RF64", 4) == 0;
    if ((!info_.rf64 && std::memcmp(p, "RIFF", 4)) || std::memcmp(p + 8, "WAVE", 4)) {
        invalid("expected little-endian RIFF/WAVE or RF64/WAVE");
    }
    const auto end = static_cast<std::uint64_t>(length);
    WideSizes wide;
    std::uint64_t pos = 12;
    if (info_.rf64) {
        if (u32(p + 4) != 0xffffffffu) invalid("missing RF64 size sentinel");
        pos = wide.read(stream_, end);
    } else if (u32(p + 4) != end - 8) {
        invalid("RIFF size disagrees with file length");
    }
    bool have_format = false;
    std::uint64_t audio_offset = 0, audio_bytes = 0;
    while (pos < end) {
        check_interrupted();
        if (end - pos < 8) invalid("incomplete chunk header");
        stream_.seekg(static_cast<std::streamoff>(pos));
        read_exact(stream_, p, 8);
        const bool audio = std::memcmp(p, "data", 4) == 0;
        const bool format = std::memcmp(p, "fmt ", 4) == 0;
        if (!std::memcmp(p, "ds64", 4)) invalid("unexpected ds64 chunk");
        std::uint64_t size = u32(p + 4);
        if (info_.rf64) {
            if (audio && size != 0xffffffffu) invalid("missing RF64 data sentinel");
            if (size == 0xffffffffu) size = audio ? wide.audio_bytes : wide.take(u32(p));
        }
        pos += 8;
        if (size > end - pos) invalid("chunk exceeds WAVE bounds");
        if (read_cues && !std::memcmp(p, "cue ", 4)) {
            info_.cues.read(stream_, size);
        } else if (format) {
            if (have_format) invalid("duplicate fmt chunk");
            const auto prefix = std::min<std::uint64_t>(size, block.size());
            read_exact(stream_, p, static_cast<std::size_t>(prefix));
            parse_format(p, size, info_, allow_float);
            have_format = true;
        } else if (audio) {
            if (audio_offset) invalid("duplicate data chunk");
            audio_offset = pos;
            audio_bytes = size;
        }
        pos += size;
        // Some encoders (including Python wave) omit a final odd data pad.
        if ((size & 1u) && !(audio && pos == end)) {
            if (pos == end) invalid("missing chunk padding");
            ++pos;
        }
    }
    if (!wide.extra.empty()) invalid("unused RF64 size table entries");
    if (!have_format || !audio_offset) invalid("missing fmt or data chunk");
    if (!audio_bytes) invalid("empty data chunk");
    const auto stride = info_.channels * (info_.bits / 8);

    // Some FFmpeg versions count a final RIFF pad in ds64.dataSize. Only
    // accept the exception if a real sample count corroborates that byte.
    if (wide.samples && !(audio_bytes & 1u) && audio_offset + audio_bytes == end &&
        (audio_bytes - 1) % stride == 0 && (audio_bytes - 1) / stride == wide.samples) {
        stream_.seekg(static_cast<std::streamoff>(end - 1));
        read_exact(stream_, p, 1);
        if (*p != 0) invalid("RF64 counted padding byte is not zero");
        --audio_bytes;
    }
    if (audio_bytes % stride != 0) invalid(info_.ieee_float ? "incomplete float sample frame" : "incomplete PCM sample frame");
    info_.samples = audio_bytes / stride;
    if (read_cues) info_.cues.validate(info_.samples);
    if (wide.samples && wide.samples != info_.samples) invalid("inconsistent RF64 sample count");
    if (info_.channels == 2) set_pair(1, 2);
    audio_offset_ = audio_offset;
    seek(0);
    buffer_.resize(65536);
}

void WaveReader::set_pair(unsigned left, unsigned right) {
    if (!left || !right || left > info_.channels || right > info_.channels || left == right) {
        throw std::invalid_argument("expected two distinct channels within the WAV channel count");
    }
    pair_left_ = static_cast<std::uint16_t>(left - 1);
    pair_right_ = static_cast<std::uint16_t>(right - 1);
}

void WaveReader::seek(std::uint64_t sample) {
    if (sample > info_.samples) throw std::logic_error("seek past audio data");
    const auto stride = info_.channels * (info_.bits / 8);
    stream_.seekg(static_cast<std::streamoff>(audio_offset_ + sample * stride));
    if (!stream_) invalid("cannot seek to selected audio");
    consumed_ = sample;
}

void WaveReader::read(AudioFrame& frame, Channel channel, std::size_t count, std::size_t retained) {
    const bool keep_pair = !frame.left.empty();
    if ((keep_pair || channel.requires_pair()) && pair_left_ == pair_right_) {
        throw std::logic_error("stereo analysis requires a resolved channel pair");
    }
    if (channel.mode == ChannelMode::speaker || channel.index > info_.channels ||
        (channel.mode == ChannelMode::number && !channel.index)) {
        throw std::logic_error("unresolved or invalid WAV channel");
    }
    if (count > info_.samples - consumed_) throw std::logic_error("read past audio data");
    const auto advance = [count, retained](std::vector<double>& values) {
        if (retained > values.size() || count > values.size() - retained) {
            throw std::logic_error("audio frame buffer is too small");
        }
        if (retained) {
            const auto skip = values.size() - retained;
            std::memmove(values.data(), values.data() + skip, retained * sizeof(double));
        }
        return values.data() + retained;
    };
    auto* out = advance(frame.samples);
    auto* left = keep_pair ? advance(frame.left) : nullptr;
    auto* right = keep_pair ? advance(frame.right) : nullptr;
    transfer(count, channel, out, left, right);
}

void WaveReader::observe_channels(std::function<void(const double*)> observer) {
    channel_frame_.resize(info_.channels);
    observer_ = std::move(observer);
}

void WaveReader::enable_meters() {
    meters_.assign(info_.channels, info_.ieee_float ? ChannelMeter{} : ChannelMeter(info_.valid_bits));
}

const std::vector<ChannelMeter>& WaveReader::measure_through(std::uint64_t end) {
    if ((meters_.empty() && !observer_) || end < consumed_ || end > info_.samples) {
        throw std::logic_error("invalid channel measurement range");
    }
    // STFT consumers stop at the last complete frame. Include any remaining
    // real audio in the channel meters and observer without padding.
    transfer(end - consumed_, {}, nullptr, nullptr, nullptr);
    return meters_;
}

void WaveReader::transfer(std::uint64_t count, Channel channel, double* out, double* left, double* right) {
    const auto bytes = info_.bits / 8;
    const auto stride = info_.channels * bytes;
    const auto padding = (std::uint32_t{1} << (info_.bits - info_.valid_bits)) - 1;
    const auto sample = [bytes, floating = info_.ieee_float](const Byte* p) {
        return floating ? float_sample::decode(p, bytes) : decode(p, bytes);
    };
    const bool measure = !meters_.empty();
    const bool paired = left || channel.requires_pair();
    const bool observe = static_cast<bool>(observer_);
    const bool single = !measure && !observe && !left && channel.mode == ChannelMode::number;
    // Stereo always fits the direct pair path. Wider files need all channels
    // only when metering them, observing them or computing the complete mix.
    const bool direct = info_.channels == 2 || (paired && !measure && !observe && channel.mode != ChannelMode::mix);
    while (count) {
        check_interrupted();
        const auto batch = static_cast<std::size_t>(std::min<std::uint64_t>(count, buffer_.size() / stride));
        read_exact(stream_, buffer_.data(), batch * stride);
        const auto* p = buffer_.data();
        if (info_.ieee_float) {
            // Validate every channel in the block before any sample can
            // reach arithmetic. This also rejects signaling NaNs safely.
            for (std::size_t j = 0; j < batch * info_.channels; ++j) {
                if (!float_sample::valid(p + j * bytes, bytes)) {
                    invalid("IEEE float value must be finite and in [-1, 1] at sample " +
                            std::to_string(consumed_ + j / info_.channels) + ", channel " +
                            std::to_string(1 + j % info_.channels));
                }
            }
        } else if (padding) {
            // A decoded sample frame must be well formed in every channel,
            // independent of which signal is routed to analysis.
            for (std::size_t j = 0; j < batch * info_.channels; ++j) {
                if (pcm_word(p + j * bytes, bytes) & padding) {
                    invalid("nonzero PCM padding at sample " +
                            std::to_string(consumed_ + j / info_.channels) + ", channel " +
                            std::to_string(1 + j % info_.channels));
                }
            }
        }
        for (std::size_t i = 0; i < batch; ++i, p += stride) {
            if (single) {
                *out++ = sample(p + (channel.index - 1) * bytes);
                continue;
            }
            double l = 0, r = 0, selected = 0;
            if (direct) {
                l = sample(p + pair_left_ * bytes);
                r = sample(p + pair_right_ * bytes);
                if (observe) {
                    channel_frame_[pair_left_] = l;
                    channel_frame_[pair_right_] = r;
                }
                if (measure) {
                    meters_[pair_left_].add(l);
                    meters_[pair_right_].add(r);
                }
                if (channel.mode == ChannelMode::number) {
                    const auto index = channel.index - 1;
                    if (index == pair_left_) selected = l;
                    else if (index == pair_right_) selected = r;
                    else selected = sample(p + index * bytes);
                } else if (channel.mode == ChannelMode::mix) {
                    selected = (l + r) * 0.5;
                }
            } else {
                double sum = 0;
                for (unsigned c = 0; c < info_.channels; ++c) {
                    const double x = sample(p + c * bytes);
                    if (measure) meters_[c].add(x);
                    if (observe) channel_frame_[c] = x;
                    if (paired) {
                        if (c == pair_left_) l = x;
                        if (c == pair_right_) r = x;
                    }
                    if (channel.index == c + 1) selected = x;
                    sum += x;
                }
                if (channel.mode == ChannelMode::mix) selected = sum / info_.channels;
            }
            if (observe) observer_(channel_frame_.data());
            if (!out) continue;  // Meter-only tail.
            if (left) {
                *left++ = l;
                *right++ = r;
            }
            if (channel.mode == ChannelMode::mid) selected = (l + r) * 0.5;
            if (channel.mode == ChannelMode::side) selected = (l - r) * 0.5;
            *out++ = selected;
        }
        count -= batch;
        consumed_ += batch;
    }
}

}  // namespace sweepglass
