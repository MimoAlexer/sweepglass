#include "inspect.hpp"

#include "image.hpp"
#include "band_writer.hpp"
#include "bands.hpp"
#include "mel.hpp"
#include "pcm32.hpp"
#include "geometry.hpp"
#include "numeric.hpp"
#include "matrix.hpp"
#include "comparison_source.hpp"
#include "loudness.hpp"
#include "noise_robust.hpp"

#include <algorithm>
#include <ostream>
#include <string>

namespace sweepglass {
namespace {

std::string layout(std::uint32_t mask) {
    if (!mask) return "null";
    std::string result = "[";
    for (unsigned bit = 0; bit < 32; ++bit) {
        if (!(mask & (std::uint32_t{1} << bit))) continue;
        if (result.size() > 1) result += ", ";
        if (bit < speakers.size()) result += '"' + std::string(speakers[bit]) + '"';
        else result += "null";  // Retain unknown slots without guessing a speaker.
    }
    return result + "]";
}

void loudness_fields(std::ostream& out, const LoudnessPlan& plan, const Options& opts, const Routing& routes) {
    const auto count = [&](std::uint64_t n) { return plan.supported_rate ? std::to_string(n) : std::string("null"); };
    out << "  \"loudness\": {\n";
    if (!routes.loudness_weights.empty()) {
        out << "    \"channel\": \"" << opts.loudness_mode << "\",\n"
            << "    \"channel_weights\": " << routes.weights_json() << ",\n";
    }
    if (opts.target_lufs) {
        out << "    \"target_lufs\": " << number(*opts.target_lufs) << ",\n"
            << "    \"ceiling_dbtp\": " << number(opts.ceiling_dbtp) << ",\n";
    }
    if (opts.loudness_range) {
        out << "    \"range_windows\": " << count(plan.range_windows()) << ",\n"
            << "    \"range_buffer_bytes\": " << count(plan.range_windows() * sizeof(double)) << ",\n";
    }
    out << "    \"supported_rate\": " << (plan.supported_rate ? "true" : "false") << ",\n"
        << "    \"history_rows\": " << count(plan.history_rows) << ",\n"
        << "    \"momentary_blocks\": " << count(plan.momentary_blocks) << ",\n"
        << "    \"short_term_blocks\": " << count(plan.short_term_blocks) << ",\n"
        << "    \"unused_tail_samples\": " << count(plan.unused_tail_samples) << ",\n"
        << "    \"summary_buffer_bytes\": " << count(plan.summary_buffer_bytes) << ",\n"
        << "    \"summary_fits_limits\": " << (plan.summary_fits_limits ? "true" : "false") << "\n  },\n";
}

void matrix_fields(std::ostream& out, const Selection& region) {
    const auto fields = [&](MatrixType type, const char* dtype) {
        const auto plan = plan_matrix(region.frames, region.bins(), type);
        out << "{\"dtype\": \"" << dtype << "\", \"fits_limits\": " << (plan.fits ? "true" : "false")
            << ", \"file_bytes\": " << (plan.fits ? std::to_string(plan.file_bytes) : "null") << "}";
    };
    out << "  \"matrices\": {\n"
        << "    \"rows\": " << region.frames << ",\n"
        << "    \"columns\": " << region.bins() << ",\n"
        << "    \"amplitude\": ";
    fields(MatrixType::amplitude, "<f8");
    out << ",\n    \"complex\": ";
    fields(MatrixType::phasor, "<c16");
    out << "\n  },\n";
}

void audio_fields(std::ostream& out, const AudioClip& clip, const char* pad = "") {
    const auto audio = clip.plan();
    if (clip.detecting()) {
        out << pad << "    \"cue_source\": \"" << cue_source_name(clip.source) << "\",\n"
            << pad << "    \"cue_count\": null,\n"
            << pad << "    \"cue_count_upper_bound\": " << clip.upper_bound << ",\n"
            << pad << "    \"file_bytes_upper_bound\": "
            << (audio.fits ? std::to_string(audio.file_bytes) : "null") << ",\n";
    }
    if (clip.cues) out << pad << "    \"cue_count\": " << clip.cue_count() << ",\n";
    if (clip.encoding == WaveEncoding::float64) out << pad << "    \"encoding\": \"ieee_float\",\n";
    out << pad << "    \"channels\": " << clip.channels << ",\n"
        << pad << "    \"bits_per_sample\": " << 8 * clip.bytes() << ",\n"
        << pad << "    \"samples\": " << clip.samples << ",\n"
        << pad << "    \"fits_limits\": " << (audio.fits ? "true" : "false") << ",\n"
        << pad << "    \"container\": " << (!audio.fits ? "null" : audio.rf64 ? "\"RF64\"" : "\"RIFF\"") << ",\n"
        << pad << "    \"data_bytes\": " << (audio.fits ? std::to_string(audio.data_bytes) : "null") << ",\n"
        << pad << "    \"file_bytes\": " << (audio.fits && !clip.detecting() ? std::to_string(audio.file_bytes) : "null") << "\n" << pad << "  },\n";
}

}  // namespace

void inspect(std::ostream& out, const Options& opts, const WaveInfo& wave,
             const Selection& region, const Routing& routes, const WaveInfo* reference,
             const ComparisonSource* comparison) {
    const auto seconds = [&wave](std::uint64_t samples) {
        return number(static_cast<double>(samples) / wave.rate);
    };
    const auto mono = mono_clip(opts, wave, region);
    const OctaveBands bands(opts.fft, wave.rate, region.first_bin, region.last_bin,
                            opts.window, opts.bands_per_octave);
    const auto columns = std::min<std::uint64_t>(opts.columns, region.samples);
    const auto first_center = region.start + opts.window / 2;
    const auto last_offset = (region.frames - 1) * opts.hop;
    const auto ignored = region.samples > opts.window ? region.samples - last_offset - opts.window : 0;
    const auto padded = region.samples < opts.window ? opts.window - region.samples : 0;
    const double step = static_cast<double>(wave.rate) / opts.fft;
    std::string mel_rows = "null", empty_filters = "null";
    if (region.first_bin < region.last_bin) {
        const MelBank mel(opts.fft, wave.rate, region.first_bin, region.last_bin, opts.window, opts.mel_bands);
        const auto& filters = mel.filters();
        mel_rows = count_product(region.frames, opts.mel_bands);
        empty_filters = std::to_string(std::count_if(filters.begin(), filters.end(),
                                                     [](const auto& f) { return f.bins == 0; }));
    }
    const auto low = std::max(region.first_bin, opts.log_frequency ? 1u : 0u);
    const auto plan = plan_image(region.frames, region.last_bin - low + 1, opts.limits);
    // Two adjacent bins cannot both be distinct local maxima.
    const auto max_peaks = std::min(opts.top, (region.bins() + 1) / 2);
    out << "{\n"
        << "  \"version\": \"" << version << "\",\n"
        << "  \"input\": {\n";
    if (wave.ieee_float) out << "    \"encoding\": \"ieee_float\",\n";
    out << "    \"container\": \"" << (wave.rf64 ? "RF64" : "RIFF") << "\",\n"
        << "    \"sample_rate_hz\": " << wave.rate << ",\n"
        << "    \"bits_per_sample\": " << wave.bits << ",\n"
        << "    \"valid_bits_per_sample\": " << wave.valid_bits << ",\n"
        << "    \"channel_mask\": " << wave.channel_mask << ",\n"
        << "    \"speakers\": " << layout(wave.channel_mask) << ",\n"
        << "    \"channels\": " << wave.channels << ",\n"
        << "    \"cue_count\": " << wave.cues.points().size() << ",\n"
        << "    \"samples_per_channel\": " << wave.samples << ",\n"
        << "    \"duration_s\": " << seconds(wave.samples) << "\n  },\n"
        << "  \"pair\": ";
    if (routes.pair) {
        out << "{\"left\": " << routes.pair->left << ", \"right\": " << routes.pair->right << "},\n";
    } else {
        out << "null,\n";
    }
    out << "  \"selection\": {\n"
        << "    \"channel\": \"" << opts.channel.label() << "\",\n"
        << "    \"start_sample\": " << region.start << ",\n"
        << "    \"end_sample_exclusive\": " << region.start + region.samples << ",\n"
        << "    \"samples\": " << region.samples << ",\n"
        << "    \"first_bin\": " << region.first_bin << ",\n"
        << "    \"last_bin\": " << region.last_bin << ",\n"
        << "    \"minimum_hz\": " << number(region.first_bin * step) << ",\n"
        << "    \"maximum_hz\": " << number(region.last_bin * step) << "\n  },\n"
        << "  \"stft\": {\n"
        << "    \"window\": \"periodic_hann\",\n"
        << "    \"window_samples\": " << opts.window << ",\n"
        << "    \"zero_padding_per_frame\": " << opts.fft - opts.window << ",\n"
        << "    \"fft\": " << opts.fft << ",\n"
        << "    \"hop\": " << opts.hop << ",\n"
        << "    \"bin_hz\": " << number(step) << ",\n"
        << "    \"hop_s\": " << seconds(opts.hop) << ",\n"
        << "    \"frames\": " << region.frames << ",\n"
        << "    \"bins\": " << region.bins() << ",\n"
        << "    \"first_center_s\": " << seconds(first_center) << ",\n"
        << "    \"last_center_s\": " << seconds(first_center + last_offset) << ",\n"
        << "    \"padded_samples\": " << padded << ",\n"
        << "    \"ignored_tail_samples\": " << ignored << "\n  },\n"
        << "  \"audio\": {\n";
    audio_fields(out, mono);
    out << "  \"float_audio\": {\n";
    audio_fields(out, mono.floating());
    matrix_fields(out, region);
    const auto features = plan_matrix(region.frames, opts.feature_columns(), MatrixType::amplitude);
    const bool feature_fits = region.bins() > 1 && features.fits;
    out << "  \"feature_matrix\": {\n"
        << "    \"rows\": " << region.frames << ",\n"
        << "    \"columns\": " << opts.feature_columns() << ",\n"
        << "    \"dtype\": \"<f8\",\n"
        << "    \"fits_limits\": " << (feature_fits ? "true" : "false") << ",\n"
        << "    \"file_bytes\": " << (feature_fits ? std::to_string(features.file_bytes) : "null")
        << "\n  },\n";
    loudness_fields(out, plan_loudness(region.samples, wave.rate), opts, routes);
    if (routes.pair) {
        const auto stereo = aligned_clip(opts, wave, region);
        out << "  \"aligned_audio\": {\n"
            << "    \"lag_samples\": " << opts.lag() << ",\n"
            << "    \"invert_right\": " << (opts.invert_right ? "true" : "false") << ",\n"
            << "    \"left_start_sample\": " << stereo.start << ",\n"
            << "    \"right_start_sample\": " << region.start + (opts.lag() > 0 ? opts.trim() : 0) << ",\n";
        audio_fields(out, stereo);
    } else {
        out << "  \"aligned_audio\": null,\n";
    }
    if (comparison) {
        const auto& other = comparison->info();
        out << "  \"comparison\": {\n"
            << "    \"channel\": \"" << opts.reference_channel.label() << "\",\n"
            << "    \"channels\": " << other.channels << ",\n"
            << "    \"sample_rate_hz\": " << other.rate << ",\n"
            << "    \"bits_per_sample\": " << other.bits << ",\n"
            << "    \"valid_bits_per_sample\": " << other.valid_bits << ",\n"
            << "    \"encoding\": \"" << (other.ieee_float ? "ieee_float" : "integer_pcm") << "\",\n"
            << "    \"container\": \"" << (other.rf64 ? "RF64" : "RIFF") << "\",\n"
            << "    \"samples_per_channel\": " << other.samples << ",\n"
            << "    \"start_sample\": " << comparison->start() << ",\n"
            << "    \"end_sample_exclusive\": " << comparison->start() + region.samples << ",\n"
            << "    \"pair_audio\": {\n";
        audio_fields(out, mono.floating(2), "  ");
        out << "    \"difference_audio\": {\n";
        audio_fields(out, mono.floating(), "  ");
        out << "    \"samples\": " << region.samples << "\n  },\n";
    }
    if (opts.noise_range) {
        const auto range = *opts.noise_range;
        out << "  \"noise_reference\": {\n";
        if (opts.robust_noise) {
            const auto blocks = RobustNoise::blocks(range.frames(opts.window, opts.hop));
            out << "    \"estimator\": \"robust\",\n"
                << "    \"blocks\": " << blocks << ",\n";
        }
        if (reference) {
            if (reference->ieee_float) out << "    \"encoding\": \"ieee_float\",\n";
            out << "    \"source\": \"external\",\n"
                << "    \"channel\": \"" << opts.noise_channel.label() << "\",\n"
                << "    \"channels\": " << reference->channels << ",\n"
                << "    \"bits_per_sample\": " << reference->bits << ",\n"
                << "    \"valid_bits_per_sample\": " << reference->valid_bits << ",\n"
                << "    \"sample_rate_hz\": " << reference->rate << ",\n"
                << "    \"samples_per_channel\": " << reference->samples << ",\n"
                << "    \"container\": \"" << (reference->rf64 ? "RF64" : "RIFF") << "\",\n";
        }
        out << "    \"start_sample\": " << range.start << ",\n"
            << "    \"end_sample_exclusive\": " << range.end << ",\n"
            << "    \"frames\": " << range.frames(opts.window, opts.hop) << ",\n"
            << "    \"ignored_tail_samples\": " << range.tail(opts.window, opts.hop) << ",\n"
            << "    \"noise_factor\": " << number(opts.noise_factor) << ",\n"
            << "    \"reduction_db\": " << number(opts.reduction_db) << "\n  },\n";
    }
    out << "  \"band_audio\": {\n"
        << "    \"fits_limits\": " << (mono.plan().fits && opts.hop <= opts.window / 2 ? "true" : "false") << ",\n"
        << "    \"synthesis_frames\": " << synthesis_frames(opts, region) << "\n  },\n"
        << "  \"waveform\": {\"columns\": " << columns << "},\n"
        << "  \"csv\": {\n";
    if (comparison) {
        out << "    \"comparison_rows\": " << region.bins() << ",\n"
            << "    \"comparison_frame_rows\": " << region.frames << ",\n"
            << "    \"error_ranges_upper_bound\": "
            << detection_limit(CueSource::errors, opts, region) << ",\n";
    }
    if (opts.noise_range) out << "    \"noise_profile_rows\": " << region.bins() << ",\n";
    out << "    \"cue_rows\": " << wave.cues.count(region.start, region.start + region.samples) << ",\n"
        << "    \"envelope_rows\": " << columns << ",\n"
        << "    \"spectrum_rows\": " << count_product(region.frames, region.bins()) << ",\n"
        << "    \"band_rows\": " << bands.size() << ",\n"
        << "    \"mel_rows\": " << mel_rows << ",\n"
        << "    \"mel_empty_bands\": " << empty_filters << ",\n"
        << "    \"mfcc_rows\": " << (region.bins() > 1 ? std::to_string(region.frames) : "null") << ",\n"
        << "    \"mfcc_delta_rows\": " << (region.bins() > 1 ? std::to_string(region.frames) : "null") << ",\n"
        << "    \"delta_radius\": " << opts.delta_radius << ",\n"
        << "    \"mfcc_coefficients\": " << opts.mfcc_count << ",\n"
        << "    \"mfcc_floor_db\": " << number(opts.mfcc_floor_db) << ",\n"
        << "    \"psd_rows\": " << region.bins() << ",\n"
        << "    \"channel_stats_rows\": " << wave.channels << ",\n"
        << "    \"true_peak_rows\": " << wave.channels << ",\n"
        << "    \"feature_rows\": " << region.frames << ",\n"
        << "    \"flux_rows\": " << region.frames << ",\n"
        << "    \"onset_rows_upper_bound\": "
        << detection_limit(CueSource::onsets, opts, region) << ",\n"
        << "    \"event_rows_upper_bound\": " << detection_limit(CueSource::events, opts, region) << ",\n"
        << "    \"harmonic_rows\": "
        << (opts.fundamental_hz ? count_product(region.frames, opts.harmonic_count) : "null") << ",\n"
        << "    \"note_rows_upper_bound\": " << detection_limit(CueSource::notes, opts, region) << ",\n"
        << "    \"chord_rows_upper_bound\": " << region.frames / opts.chord_min << ",\n"
        << "    \"triad_rows\": " << region.frames << ",\n"
        << "    \"triad_db\": " << number(opts.triad_db) << ",\n"
        << "    \"chroma_rows\": " << region.frames << ",\n"
        << "    \"pitch_rows\": " << region.frames << ",\n"
        << "    \"coherence_rows\": " << (routes.pair ? std::to_string(region.bins()) : "null") << ",\n"
        << "    \"delay_rows\": " << (routes.pair ? std::to_string(region.frames) : "null") << ",\n"
        << "    \"stereo_rows\": " << (routes.pair ? std::to_string(region.frames) : "null") << ",\n"
        << "    \"peak_rows_upper_bound\": " << count_product(region.frames, max_peaks) << "\n  },\n";
    if (region.bins() < 2) {
        out << "  \"mel_image\": null,\n";
    } else {
        const auto mel = plan_image(region.frames, opts.mel_bands, opts.limits);
        out << "  \"mel_image\": {\"width\": " << mel.width << ", \"height\": " << mel.height
            << ", \"pixel_count\": " << count_product(mel.width, mel.height)
            << ", \"fits_limits\": " << (mel.fits() ? "true" : "false") << "},\n";
    }
    const auto chroma = plan_image(region.frames, 12, {opts.limits.width, 12});
    const bool chroma_fits = chroma.fits() && (!opts.limits.height || opts.limits.height >= 12);
    out << "  \"chroma_image\": {\"width\": " << chroma.width << ", \"height\": 12"
        << ", \"pixel_count\": " << count_product(chroma.width, 12)
        << ", \"fits_limits\": " << (chroma_fits ? "true" : "false") << "},\n";
    out << "  \"image\": {\n";
    if (opts.reassign_image) out << "    \"reassigned\": true,\n";
    out << "    \"floor_db\": " << number(opts.display_floor()) << ",\n"
        << "    \"ceiling_db\": " << number(opts.ceiling_db) << ",\n"
        << "    \"scale\": \"" << (opts.log_frequency ? "logarithmic" : "linear") << "\",\n"
        << "    \"first_bin\": " << low << ",\n"
        << "    \"last_bin\": " << region.last_bin << ",\n"
        << "    \"width\": " << plan.width << ",\n"
        << "    \"height\": " << plan.height << ",\n"
        << "    \"pixel_count\": " << count_product(plan.width, plan.height) << ",\n"
        << "    \"fits_limits\": " << (plan.fits() ? "true" : "false") << ",\n"
        << "    \"limit_width\": " << ImagePlan::limit_width << ",\n"
        << "    \"limit_pixels\": " << ImagePlan::limit_pixels << "\n  }\n}\n";
    out.flush();
    if (!out) throw std::runtime_error("cannot write inspection data");
}

}  // namespace sweepglass
