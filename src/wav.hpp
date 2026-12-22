#pragma once

#include "channel.hpp"
#include "meter.hpp"
#include "cue_table.hpp"

#include <cstddef>
#include <cstdint>
#include <filesystem>
#include <fstream>
#include <functional>
#include <string>
#include <vector>

namespace sweepglass {

struct WaveInfo {
    std::uint32_t rate;
    unsigned channels;
    unsigned bits, valid_bits;
    std::uint32_t channel_mask = 0;
    bool rf64 = false, ieee_float = false;
    std::uint64_t samples;  // sample frames, independent of channel count

    CueTable cues;

    std::string precision() const {
        if (ieee_float) return std::to_string(bits) + "-bit IEEE float";
        const auto prefix = valid_bits == bits ? std::string{} : std::to_string(valid_bits) + "-in-";
        return prefix + std::to_string(bits) + "-bit PCM";
    }
};

// Stereo reports and aligned copies need the pair alongside the analysis signal.
struct AudioFrame {
    explicit AudioFrame(std::size_t size, bool keep_pair)
        : samples(size), left(keep_pair ? size : 0), right(keep_pair ? size : 0) {}
    std::vector<double> samples, left, right;
};

// A bounded, sequential decoder. Unknown chunks are skipped. Cue records
// are parsed only for inspection, cue selection and cue export.
class WaveReader {
public:
    explicit WaveReader(const std::filesystem::path& path, bool read_cues = false,
                        bool allow_float = false);
    const WaveInfo& info() const { return info_; }
    // Resolve a distinct, one-based stored pair before reading. Only
    // two-channel files have an implicit pair, in their original order.
    void set_pair(unsigned left, unsigned right);
    void seek(std::uint64_t sample);
    // Shift the previous frame's last retained samples and append count new samples.
    void read(AudioFrame& frame, Channel channel, std::size_t count, std::size_t retained = 0);
    void enable_meters();
    // End all first-pass observations before revisiting a selection.
    void clear_measurements() { observer_ = {}; meters_.clear(); }
    // Called once per decoded sample frame, in stored channel order, before mixing.
    void observe_channels(std::function<void(const double*)> observer);
    const std::vector<ChannelMeter>& measure_through(std::uint64_t end);
private:
    void transfer(std::uint64_t count, Channel channel, double* out, double* left, double* right);
    std::vector<ChannelMeter> meters_;
    std::function<void(const double*)> observer_;
    std::vector<double> channel_frame_;
    std::ifstream stream_;
    WaveInfo info_{};
    // Zero-based stored positions. Equal positions mean no resolved pair.
    std::uint16_t pair_left_ = 0, pair_right_ = 0;
    std::uint64_t consumed_ = 0, audio_offset_ = 0;
    std::vector<unsigned char> buffer_;
};

}  // namespace sweepglass
