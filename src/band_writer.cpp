#include "band_writer.hpp"
#include "interrupt.hpp"

#include <algorithm>
#include <cmath>
#include <cstring>
#include <stdexcept>

namespace sweepglass {

BandWriter::BandWriter(Output* kept, Output* residual, AudioClip clip, const Options& opts,
                       const Selection& region, const std::vector<double>& noise)
    : hop_(opts.hop),
      lead_((opts.window - 1) / hop_ * hop_), filled_(lead_),
      to_read_(region.samples), to_emit_(region.samples),
      gain_(std::pow(10.0, opts.band_gain_db / 20.0)) {
    if (hop_ > opts.window / 2) throw std::logic_error("unsupported synthesis hop");
    if (!kept && !residual) throw std::logic_error("missing synthesis output");
    if (kept) writer_.emplace(*kept, clip);
    if (residual) residual_.emplace(*residual, clip);
    const bool silent = opts.reducing_noise() && !noise.empty() &&
                        std::all_of(noise.begin(), noise.end(), [](double x) { return x == 0; });
    if (!synthesis_frames(opts, region) || (silent && region.bins() == opts.fft / 2 + 1)) {
        output_.resize(8192);
        return;
    }
    NoiseReduction reduction;
    if (opts.reducing_noise() && !silent) {
        reduction = {&noise, opts.noise_factor, std::pow(10.0, -opts.reduction_db / 20.0)};
    }
    frame_.emplace(opts.fft, region.first_bin, region.last_bin, opts.window, reduction);
    input_.resize(opts.window);
    sum_.resize(opts.window);
    divisor_.resize(hop_);
    output_.resize(hop_);
    // A sample at phase p is covered by exactly the weights at p, p+H,
    // p+2H etc. This is valid for non-divisor hops as well as the usual M/4.
    const auto& weights = frame_->weights();
    for (std::size_t i = 0; i < weights.size(); ++i) divisor_[i % hop_] += weights[i];
    for (const auto scale : divisor_) {
        if (!(scale > 0)) throw std::logic_error("uncovered synthesis sample");
    }
}

double BandWriter::quantizable(double sample) {
    const double value = sample * gain_;
    if (!std::isfinite(value)) throw std::runtime_error("nonfinite inverse-transform sample");
    // Exactly the thresholds where rounding half away from zero would
    // require a code outside signed PCM32. The encoder handles its +1 edge.
    constexpr double half = 0x1p-32;
    if (value >= 1.0 - half || value <= -1.0 - half) ++clipped_;
    return std::clamp(value, -1.0, 1.0);
}

void BandWriter::emit(const double* source, std::size_t count) {
    if (writer_) writer_->write(output_.data(), count);
    if (residual_) {
        // After the filtered words have been encoded, reuse their buffer
        // for the exact PCM32 differences. No second synthesis is needed.
        residual_clipped_ += residual_pcm32(source, output_.data(), output_.data(), count);
        residual_->write(output_.data(), count);
    }
    to_emit_ -= count;
}

void BandWriter::transform() {
    check_interrupted();
    const auto n = input_.size();
    const auto& contribution = frame_->apply(input_);
    ++transforms_;
    for (std::size_t i = 0; i < n; ++i) sum_[i] += contribution[i];

    // No later frame can contribute to the first hop of this window.
    // Discard negative-time hops and stop exactly at the real end.
    if (lead_) {
        lead_ -= hop_;
    } else {
        const auto count = static_cast<std::size_t>(std::min<std::uint64_t>(hop_, to_emit_));
        for (std::size_t i = 0; i < count; ++i) {
            output_[i] = quantizable(static_cast<double>(sum_[i] / divisor_[i]));
        }
        emit(input_.data(), count);
    }
    filled_ = n - hop_;
    std::memmove(input_.data(), input_.data() + hop_, filled_ * sizeof(double));
    std::memmove(sum_.data(), sum_.data() + hop_, filled_ * sizeof(long double));
    std::fill_n(sum_.data() + filled_, hop_, 0.0L);
}

void BandWriter::write(const double* samples, std::size_t count) {
    if (count > to_read_) throw std::logic_error("too many band input samples");
    to_read_ -= count;
    while (count) {
        if (!frame_) {
            const auto take = std::min(count, output_.size());
            for (std::size_t i = 0; i < take; ++i) output_[i] = quantizable(samples[i]);
            emit(samples, take);
            samples += take;
            count -= take;
            continue;
        }
        const auto take = std::min(count, input_.size() - filled_);
        std::copy_n(samples, take, input_.data() + filled_);
        samples += take;
        count -= take;
        filled_ += take;
        if (filled_ == input_.size()) transform();
    }
}

void BandWriter::finish(const DetectedCues* found) {
    if (to_read_) throw std::logic_error("incomplete band input");
    while (to_emit_) {
        std::fill_n(input_.data() + filled_, input_.size() - filled_, 0.0);
        transform();
    }
    if (writer_) writer_->finish(found);
    if (residual_) residual_->finish(found);
}

}  // namespace sweepglass
