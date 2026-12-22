#pragma once

#include "aligned_writer.hpp"
#include "audio_writer.hpp"
#include "band_writer.hpp"
#include "comparison_audio.hpp"
#include "comparison_source.hpp"
#include "comparison_meter.hpp"
#include "envelope.hpp"
#include "loudness_writer.hpp"
#include "wav.hpp"

#include <algorithm>
#include <cstddef>
#include <optional>
#include <stdexcept>

namespace sweepglass {

// The stream borrows these outputs. All observe the same selected timeline.
struct SignalSinks {
    Envelope* envelope = nullptr;
    AudioWriter* audio = nullptr;
    BandWriter* band = nullptr;
    AlignedWriter* aligned = nullptr;
    ChannelMeter* meter = nullptr;
    AudioWriter* precise = nullptr;
    ComparisonAudio* comparison = nullptr;
    ComparisonMeter* error = nullptr;
    LoudnessWriter* loudness = nullptr;

    bool needs_reference() const { return comparison || error; }

    bool active() const {
        return envelope || audio || band || aligned || meter || precise || loudness || needs_reference();
    }
};

// Frame analyses retain overlap. Sample-based consumers see only newly
// decoded values, then the tail beyond the last complete window.
class SignalStream {
public:
    SignalStream(WaveReader& source, Channel channel, std::uint64_t samples,
                 ComparisonSource* reference, SignalSinks sinks)
        : source_(source), channel_(channel), remaining_(samples), reference_(reference), out_(sinks) {
        if (out_.needs_reference() && !reference_) throw std::logic_error("missing comparison source");
    }

    void read(AudioFrame& frame, std::size_t count, std::size_t retained = 0) {
        read_block(frame, count, retained, reference_ != nullptr);
    }

    const std::vector<double>& reference_samples() const { return other_.value().samples; }
    std::uint64_t reference_start() const { return reference_->start(); }

    void finish() {
        if (!out_.active() || !remaining_) return;
        AudioFrame buffer(8192, out_.aligned != nullptr);
        while (remaining_) {
            const auto count = std::min<std::uint64_t>(remaining_, buffer.samples.size());
            // A frame-only comparison must never decode an unused reference tail.
            read_block(buffer, static_cast<std::size_t>(count), 0, out_.needs_reference());
        }
    }

private:
    void read_block(AudioFrame& frame, std::size_t count, std::size_t retained, bool compare) {
        if (count > remaining_) throw std::logic_error("read past selected interval");
        source_.read(frame, channel_, count, retained);
        const auto* fresh = frame.samples.data() + retained;
        if (compare) {
            if (!other_ || other_->samples.size() != frame.samples.size()) {
                other_.emplace(frame.samples.size(), false);
            }
            reference_->read(*other_, count, retained);
            const auto* other = other_->samples.data() + retained;
            if (out_.comparison) out_.comparison->write(other, fresh, count);
            if (out_.error) out_.error->write(other, fresh, count);
        }
        if (out_.aligned) {
            out_.aligned->write(frame.left.data() + retained, frame.right.data() + retained, count);
        }
        if (out_.loudness) out_.loudness->write(fresh, count);
        if (out_.audio) out_.audio->write(fresh, count);
        if (out_.precise) out_.precise->write(fresh, count);
        if (out_.band) out_.band->write(fresh, count);
        if (out_.meter) {
            for (std::size_t i = 0; i < count; ++i) out_.meter->add(fresh[i]);
        }
        if (out_.envelope) {
            for (std::size_t i = 0; i < count; ++i) out_.envelope->add(fresh[i]);
        }
        remaining_ -= count;
    }

    WaveReader& source_;
    Channel channel_;
    std::uint64_t remaining_;
    ComparisonSource* reference_;
    SignalSinks out_;
    std::optional<AudioFrame> other_;
};

}  // namespace sweepglass
