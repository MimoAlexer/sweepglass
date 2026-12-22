#include "selection.hpp"
#include "numeric.hpp"

#include <algorithm>

namespace sweepglass {
namespace {

std::uint64_t first_sample(std::uint64_t ns, const WaveInfo& wave) {
    constexpr std::uint64_t billion = 1000000000;
    // Split seconds and fractional seconds before multiplying by the rate.
    // The parser bounds whole seconds to 2^32, and the rate is a uint32_t.
    const auto seconds = ns / billion;
    if (seconds > wave.samples / wave.rate) return wave.samples;
    const auto whole = seconds * wave.rate;
    const auto fraction = ((ns % billion) * wave.rate + billion - 1) / billion;
    return whole + std::min(wave.samples - whole, fraction);
}

}  // namespace

std::uint64_t Selection::boundary(std::uint64_t frame, unsigned window, unsigned hop) const {
    if (frame > frames) throw std::logic_error("frame boundary outside selection");
    if (!frame) return start;
    if (frame == frames) return start + std::min(samples, (frames - 1) * hop + window);
    // The first integer sample at or beyond the midpoint. This works for
    // odd hops as well as nonoverlapping windows, without floating point.
    return start + frame * hop + (window - hop + 1) / 2;
}

Selection select(const Options& options, const WaveInfo& wave) {
    auto start = options.start_sample.value_or(first_sample(options.start_ns, wave));
    auto end = options.end_ns ? first_sample(*options.end_ns, wave)
                              : std::min(options.end_sample.value_or(wave.samples), wave.samples);
    if (options.start_cue || options.end_cue) {
        const auto at = [&wave](std::uint32_t id) {
            const auto sample = wave.cues.sample_for(id);
            if (!sample) throw UsageError("WAV has no cue with ID " + std::to_string(id));
            return *sample;
        };
        if (options.start_cue) start = at(*options.start_cue);
        if (options.end_cue) end = at(*options.end_cue);
        if (end <= start) throw UsageError("cue range contains no audio samples");
    }
    if (end <= start) throw UsageError("time range contains no audio samples");
    const auto count = end - start;
    const auto frames = count < options.window ? 1 : 1 + (count - options.window) / options.hop;
    const double nyquist = wave.rate / 2.0;
    if (options.fundamental_hz) {
        const auto f = *options.fundamental_hz;
        const double resolution = static_cast<double>(wave.rate) / options.window;
        if (f < 2 * resolution) {
            throw UsageError("--fundamental-hz must be at least " + number(2 * resolution)
                             + " Hz for two periods per window. Increase --window and --fft for lower tones.");
        }
        if (f * options.harmonic_count > nyquist - resolution) {
            throw UsageError("--fundamental-hz times --harmonic-count must be at most "
                             + number(nyquist - resolution) + " Hz. Reduce the harmonic count.");
        }
    }
    if (options.peak_spacing_hz > nyquist) {
        throw UsageError("--peak-spacing-hz exceeds Nyquist (" + std::to_string(nyquist) + " Hz)");
    }
    const double high = options.max_hz.value_or(nyquist);
    if (high > nyquist || options.min_hz > nyquist) {
        throw UsageError("requested frequency exceeds Nyquist (" + std::to_string(nyquist) + " Hz)");
    }
    const double step = static_cast<double>(wave.rate) / options.fft;
    // These bin centers are exactly representable because FFT sizes are powers of
    // two. Compare them directly so the next double above a bin excludes that bin.
    unsigned first = 0, last = options.fft / 2;
    while (first * step < options.min_hz) ++first;
    while (last * step > high) --last;
    if (last < first) throw UsageError("frequency range contains no FFT bin centers");
    if (options.log_frequency && last == 0) {
        throw UsageError("--log-frequency requires at least one positive bin");
    }
    return {start, count, frames, first, last};
}

}  // namespace sweepglass
