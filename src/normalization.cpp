#include "normalization.hpp"

#include "audio_writer.hpp"
#include "loudness.hpp"
#include "program_power.hpp"
#include "true_peak.hpp"

#include <cmath>
#include <limits>

namespace sweepglass {
namespace {

constexpr unsigned batch = 4096;

// Meter the exact binary64 values passed to the WAV writer. K-weighting
// starts at rest again because a change of gain can change gate membership.
class Renderer {
public:
    Renderer(Output& output, const AudioClip& clip, const GainPlan& gain, std::vector<double> weights)
        : writer_(output, clip), clip_(clip), gain_(gain), meter_(clip.rate, clip.samples, true),
          power_(clip.rate, weights), peaks_(clip.channels), data_(batch * clip.channels) {
        if (weights.size() != clip.channels) throw std::logic_error("invalid output weights");
    }

    void add(const double* input) {
        auto* frame = data_.data() + filled_ * clip_.channels;
        for (unsigned c = 0; c < clip_.channels; ++c) {
            frame[c] = input[c] * *gain_.gain_linear;
            if (std::abs(frame[c]) > 1) throw std::runtime_error("normalized sample exceeds full scale");
            peaks_[c].add(frame[c]);
        }
        meter_.add_power(power_.energy(frame));
        if (++filled_ == batch) flush();
    }

    NormalizedLevels finish(const DetectedCues* cues) {
        flush();
        writer_.finish(cues);
        double peak = 0;
        for (auto& meter : peaks_) peak = std::max(peak, meter.finalize().true_peak);
        // Finite precision can move an interpolated maximum by a few ULPs
        // when multiplying the input before, instead of after, convolution.
        const double cap = std::pow(10.0, gain_.ceiling_dbtp / 20);
        if (!(peak > 0 && peak <= cap * (1 + 32 * std::numeric_limits<double>::epsilon()))) {
            throw std::runtime_error("normalized peak differs from the plan. Check that the input is unchanged");
        }
        return {clip_.channels, clip_.channel_mask, meter_.result().integrated_lufs, 20 * std::log10(peak)};
    }

private:
    void flush() {
        if (filled_) writer_.write(data_.data(), filled_);
        filled_ = 0;
    }

    AudioWriter writer_;
    const AudioClip& clip_;
    const GainPlan& gain_;
    LoudnessMeter meter_;
    ProgramPower power_;
    std::vector<TruePeakMeter> peaks_;
    std::vector<double> data_;
    unsigned filled_ = 0;
};

}  // namespace

NormalizedLevels write_normalized(Output& output, WaveReader& reader, const AudioClip& clip,
                                  const Routing& routes, bool program, const GainPlan& gain,
                                  const DetectedCues* cues) {
    if (!gain.gain_linear) {
        throw UsageError("--normalized-audio needs a measured integrated level. "
                         "Select at least 400 ms of audio above the loudness gate");
    }
    // A simultaneous --pair selection must never reorder a program.
    const auto weights = program ? routes.loudness_weights : std::vector<double>(clip.channels, 1);
    Renderer renderer(output, clip, gain, weights);
    reader.clear_measurements();
    reader.seek(clip.start);
    if (program) {
        reader.observe_channels([&renderer](const double* frame) { renderer.add(frame); });
        reader.measure_through(clip.start + clip.samples);
        reader.clear_measurements();
    } else {
        const bool paired = clip.channels == 2;
        AudioFrame frame(batch, paired);
        auto left = clip.samples;
        while (left) {
            const auto n = static_cast<std::size_t>(std::min<std::uint64_t>(batch, left));
            reader.read(frame, routes.signal, n);
            for (std::size_t i = 0; i < n; ++i) {
                if (paired) {
                    const double pair[] = {frame.left[i], frame.right[i]};
                    renderer.add(pair);
                } else {
                    renderer.add(&frame.samples[i]);
                }
            }
            left -= n;
        }
    }
    return renderer.finish(cues);
}

}  // namespace sweepglass
