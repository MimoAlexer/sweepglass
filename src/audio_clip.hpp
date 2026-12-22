#pragma once

#include "cue_encode.hpp"
#include "pcm32.hpp"
#include "float64.hpp"
#include "selection.hpp"

#include <algorithm>

namespace sweepglass {

// These are also the row bounds reported by --inspect. A shorter aligned
// timeline may exclude detections, but it cannot create any extra ones.
inline std::uint64_t detection_limit(CueSource source, const Options& opts, const Selection& region) {
    const auto frames = region.frames;
    switch (source) {
    case CueSource::onsets: return frames < 2 ? 0 : 1 + (frames - 2) / (opts.onset_radius + 1);
    case CueSource::events: return frames / 2 + frames % 2;
    case CueSource::notes: return frames / opts.note_min;
    case CueSource::errors:
    case CueSource::error_peaks:
        return region.samples ? 1 + (region.samples - 1) / (std::uint64_t{opts.error_gap} + 2) : 0;
    default: return 0;
    }
}

// A mono selection and its filtered version have identical timelines.
// Aligned stereo uses the first (left) route as the time reference.
struct AudioClip {
    std::uint64_t start, samples;
    unsigned rate, channels;
    const CueTable* cues;
    CueSource source;
    std::size_t upper_bound;
    WaveEncoding encoding = WaveEncoding::pcm32;
    std::uint32_t channel_mask = 0;

    unsigned bytes() const { return sample_bytes(encoding); }

    bool detecting() const { return source != CueSource::none; }
    std::size_t cue_count() const {
        return cues ? cues->count(start, start + samples) : upper_bound;
    }
    AudioPlan plan() const {
        return plan_wave(encoding, samples, rate, channels, cue_bytes(cue_count()), channel_mask);
    }
    std::vector<unsigned char> header(std::uint64_t trailing, bool keep_rf64) const {
        return wave_header(encoding, samples, rate, channels, trailing, keep_rf64, channel_mask);
    }
    std::vector<unsigned char> header() const { return header(cue_bytes(cue_count()), false); }
    AudioClip floating(unsigned channel_count = 1) const {
        auto copy = *this;
        copy.encoding = WaveEncoding::float64;
        copy.channels = channel_count;
        return copy;
    }
};

inline AudioClip mono_clip(const Options& opts, const WaveInfo& wave, const Selection& region) {
    const auto limit = detection_limit(opts.embed_cues, opts, region);
    const auto capped = std::min<std::uint64_t>(limit, CueTable::limit);
    return {region.start, region.samples, wave.rate, 1, opts.copy_cues ? &wave.cues : nullptr,
            opts.embed_cues, static_cast<std::size_t>(capped)};
}

inline AudioClip normalized_clip(const Options& opts, const WaveInfo& wave, const AudioClip& mono) {
    if (opts.loudness_mode == "pair") return mono.floating(2);
    if (opts.loudness_mode != "program") return mono.floating();
    auto clip = mono.floating(wave.channels);
    clip.channel_mask = wave.channel_mask;
    return clip;
}

inline std::uint64_t aligned_start(const Options& opts, const Selection& region) {
    return region.start + (opts.lag() < 0 ? opts.trim() : 0);
}

inline AudioClip aligned_clip(const Options& opts, const WaveInfo& wave, const Selection& region) {
    auto clip = mono_clip(opts, wave, region);
    clip.start = aligned_start(opts, region);
    clip.samples -= opts.trim();  // run() has already checked that the overlap is nonempty.
    clip.channels = 2;
    return clip;
}

}  // namespace sweepglass
