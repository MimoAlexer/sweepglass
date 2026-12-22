#include "noise_input.hpp"

#include "interrupt.hpp"
#include "noise_profile.hpp"
#include "noise_robust.hpp"
#include "routing.hpp"
#include "spectrum.hpp"

namespace sweepglass {

NoiseInput::NoiseInput(Options& opts, WaveReader& input, Channel signal)
    : input_(input), signal_(signal) {
    if (!opts.noise_file.empty()) {
        reference_.emplace(opts.noise_file, opts.allow_float, input.info().rate,
                           opts.noise_channel, "--noise-file", "--noise-channel");
        const auto& info = reference_->info();
        signal_ = reference_->channel();
        if (!opts.noise_range) opts.noise_range = NoiseRange{0, info.samples};
    }
    if (opts.noise_range) {
        const auto range = *opts.noise_range;
        const auto& info = reference_ ? reference_->info() : input.info();
        if (range.end > info.samples) throw UsageError("--noise-range extends beyond the reference recording");
        if (range.end - range.start < opts.window) {
            throw UsageError("noise reference must include at least one complete --window (default --fft)");
        }
    }
}

std::vector<double> NoiseInput::learn(const Options& opts) {
    if (!opts.noise_range) return {};
    auto& reader = reference_ ? reference_->reader() : input_;
    const auto range = *opts.noise_range;
    const auto count = range.frames(opts.window, opts.hop);
    Spectrum spectrum(opts.fft, opts.window);
    AudioFrame audio(opts.window, false);
    const auto collect = [&](auto& profile) {
        try {
            reader.seek(range.start);
            for (std::uint64_t frame = 0; frame < count; ++frame) {
                check_interrupted();
                const auto fresh = frame ? opts.hop : opts.window;
                reader.read(audio, signal_, fresh, opts.window - fresh);
                profile.observe(spectrum.analyze(audio.samples));
            }
        } catch (const std::runtime_error& error) {
            const std::string source = reference_ ? "--noise-file" : "--noise-range";
            throw std::runtime_error(source + ": " + error.what());
        }
        return profile.raw_power();
    };
    if (opts.robust_noise) {
        RobustNoise profile(opts.fft, opts.window, count);
        return collect(profile);
    }
    NoiseProfile profile(opts.fft, opts.window);
    return collect(profile);
}

}  // namespace sweepglass
