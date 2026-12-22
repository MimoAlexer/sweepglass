#include "aligned_writer.hpp"
#include "audio_writer.hpp"
#include "band_writer.hpp"
#include "batch.hpp"
#include "csv.hpp"
#include "signal_stream.hpp"
#include "image.hpp"
#include "reassigned_grid.hpp"
#include "geometry.hpp"
#include "help.hpp"
#include "inspect.hpp"
#include "interrupt.hpp"
#include "options.hpp"
#include "numeric.hpp"
#include "matrix_writer.hpp"
#include "loudness_writer.hpp"
#include "stored_peaks.hpp"
#include "noise_input.hpp"
#include "comparison_source.hpp"
#include "comparison_report.hpp"
#include "comparison_audio.hpp"
#include "output.hpp"
#include "plot.hpp"
#include "phase.hpp"
#include "peak_filter.hpp"
#include "routing.hpp"
#include "selection.hpp"
#include "spectrum.hpp"
#include "summary.hpp"
#include "wav.hpp"

#include <algorithm>
#include <cmath>
#include <complex>
#include <iostream>
#include <memory>
#include <optional>
#include <sstream>
#include <string>
#include <vector>

namespace sweepglass {
namespace {

std::string quantity(std::uint64_t count, const char* unit) {
    return std::to_string(count) + " " + unit + (count == 1 ? "" : "s");
}

bool process_frames(SignalStream& signal, unsigned rate, const Options& opts, const Selection& region,
                    Heatmap* image, const CsvFiles& csv, CsvTables& tables, MatrixFiles& matrices) {
    const auto frames = region.frames;
    const double minimum = floor_amplitude(opts.floor_db);
    const bool summarize_bins = opts.measuring_summary() || csv.bins || csv.psd || opts.using_mel() || opts.measuring_chroma() ||
                                opts.measuring_bands() || opts.measuring_flux();
    const bool analyze_signal = image || csv.comparison || matrices.active() || csv.peaks || csv.tracks || summarize_bins ||
                                csv.features || opts.detecting_events();
    std::optional<Spectrum> spectrum;
    if (analyze_signal || csv.coherence) spectrum.emplace(opts.fft, opts.window);
    const bool pair = csv.stereo || csv.delay;
    if (!spectrum && !opts.measuring_pitch() && !csv.harmonics && !pair && !csv.comparison_frames) return false;
    AudioFrame audio(opts.window, pair || csv.coherence || !opts.aligned_audio.empty());
    std::vector<std::complex<double>> left, right, coefficients;
    std::optional<PeakFilter> filter;
    if (opts.prominence_db || opts.peak_spacing_hz > 0) {
        filter.emplace(opts.fft, rate, opts.prominence_db, opts.peak_spacing_hz);
    }
    std::optional<Reassignment> reassignment;
    if (opts.reassign || opts.reassign_image) reassignment.emplace(opts.fft, opts.window, rate);
    std::optional<ReassignedGrid> grid;
    if (image && opts.reassign_image) {
        grid.emplace(image->axis(), frames, image->size().width, opts.fft, opts.window, opts.hop, rate);
    }
    std::optional<PhaseMeter> phase;
    if (opts.phase) phase.emplace(opts.fft, opts.hop, rate);
    std::optional<Comparison> comparison;
    if (csv.comparison) comparison.emplace(opts.fft, rate, region.first_bin, region.last_bin, opts.window);
    const bool keep_coefficients = phase || reassignment || matrices.complex() || comparison;
    const auto& samples = audio.samples;
    const auto valid = static_cast<std::size_t>(std::min<std::uint64_t>(region.samples, opts.window));
    signal.read(audio, valid);
    for (std::uint64_t frame = 0; frame < frames; ++frame) {
        check_interrupted();
        if (frame) signal.read(audio, opts.hop, opts.window - opts.hop);
        const auto start = region.start + frame * opts.hop;
        if (pair) tables.write_pair(frame, start, audio.left, audio.right, valid);
        if (csv.harmonics) tables.write_harmonics(frame, start, samples, valid);
        if (opts.measuring_pitch()) tables.write_pitch(frame, start, samples, valid);
        if (csv.coherence) {
            spectrum->coefficients(audio.left, left);
            spectrum->coefficients(audio.right, right);
            tables.update_coherence(left, right);
        }
        if (csv.comparison_frames) {
            tables.write_comparison_frame(frame, start, signal.reference_start() + frame * opts.hop,
                                          signal.reference_samples(), samples, valid);
        }
        if (!analyze_signal) continue;
        const auto& amplitudes = spectrum->analyze(samples, keep_coefficients ? &coefficients : nullptr);
        if (comparison) comparison->observe(coefficients, samples, signal.reference_samples());
        if (matrices.active()) matrices.write(amplitudes, coefficients);
        const auto* phases = phase ? &phase->update(coefficients) : nullptr;
        std::optional<ReassignedFrame> positions;
        if (reassignment) {
            positions.emplace(reassignment->estimate(samples, coefficients), amplitudes, minimum, rate, valid);
        }
        const auto* reassigned = opts.reassign ? &*positions : nullptr;
        if (grid) image->add_reassigned(frame, amplitudes, *positions, *grid);
        else if (image) image->add(frame, amplitudes);
        if (csv.peaks || opts.tracking()) {
            // With filters, a lower-ranked candidate may fill a rejected peak's slot.
            const auto limit = filter ? (region.bins() + 1) / 2 : opts.top;
            auto ranked = peaks(amplitudes, limit, minimum, region.first_bin, region.last_bin);
            if (filter) ranked = filter->apply(amplitudes, ranked, opts.top);
            tables.write_peaks(frame, start, amplitudes, ranked, phases,
                               opts.prominence_db ? &*filter : nullptr, reassigned);
        }
        if (csv.features || opts.detecting_events()) {
            tables.write_metrics(frame, start, samples, valid, amplitudes);
        }
        if (summarize_bins) tables.write_bins(frame, start, amplitudes, phases, reassigned);
    }
    if (comparison) tables.write_comparison(*comparison);
    return true;
}

int run(Options opts, OutputSet& outputs, std::ostream& json) {
    WaveReader reader(opts.input, opts.reading_cues(), opts.allow_float);
    const auto& wave = reader.info();
    if (opts.rate_dependent_grid()) opts.resolve_grid(wave.rate);
    const auto routes = resolve_routes(opts, wave);
    if (routes.pair) reader.set_pair(routes.pair->left, routes.pair->right);
    NoiseInput noise_input(opts, reader, routes.signal);
    const auto region = select(opts, wave);
    if (opts.trim() >= region.samples) {
        throw UsageError("the magnitude of --lag-samples must be smaller than the selected sample count");
    }
    std::optional<ComparisonSource> other;
    if (!opts.reference.empty()) other.emplace(opts, wave.rate, region);
    auto* reference = other ? &*other : nullptr;
    if (opts.inspect) {
        inspect(json, opts, wave, region, routes, noise_input.external_info(), reference);
        return 0;
    }
    if (opts.using_mel() && region.first_bin == region.last_bin) {
        const std::string flag = !opts.mel_csv.empty() ? "--mel" : !opts.mfcc_csv.empty() ? "--mfcc"
                               : !opts.mfcc_deltas.empty() ? "--mfcc-deltas"
                               : !opts.features_npz.empty() ? "--features-npz"
                               : !opts.mel_png.empty() ? "--mel-png" : "--mel-plot";
        throw UsageError(flag + " requires at least two selected FFT bins. Increase --fft or widen the frequency range");
    }
    if (!opts.features_npz.empty() &&
        !plan_matrix(region.frames, opts.feature_columns(), MatrixType::amplitude).fits) {
        throw UsageError("--features-npz exceeds the NPY size limit. Select a shorter interval or fewer filters.");
    }
    const auto mono = mono_clip(opts, wave, region);
    const auto stereo = aligned_clip(opts, wave, region);
    if ((!opts.audio.empty() || opts.reconstructing()) && !mono.plan().fits) {
        const auto name = !opts.audio.empty() ? "--audio" :
                          !opts.band_audio.empty() ? "--band-audio" : "--residual-audio";
        throw UsageError(std::string(name) + " would exceed the PCM32 byte-rate field or file size limit");
    }
    if ((!opts.float_audio.empty() || !opts.difference_audio.empty()) && !mono.floating().plan().fits) {
        const auto name = !opts.float_audio.empty() ? "--float-audio" : "--difference-audio";
        throw UsageError(std::string(name) + " would exceed the IEEE binary64 byte-rate field or file size limit");
    }
    if (!opts.pair_audio.empty() && !mono.floating(2).plan().fits) {
        throw UsageError("--pair-audio would exceed the IEEE binary64 byte-rate field or file size limit");
    }
    if (!opts.aligned_audio.empty() && !stereo.plan().fits) {
        throw UsageError("--aligned-audio would exceed the PCM32 byte-rate field or file size limit");
    }
    const auto normalized = normalized_clip(opts, wave, mono);
    if (!opts.normalized_audio.empty() && !normalized.plan().fits) {
        throw UsageError("--normalized-audio would exceed the IEEE binary64 byte-rate field or file size limit");
    }
    auto* normalized_output = outputs.open(opts.normalized_audio);
    std::optional<LoudnessWriter> loudness;
    if (opts.measuring_loudness()) {
        const auto plan = plan_loudness(region.samples, wave.rate);
        if (!plan.supported_rate) {
            throw UsageError("--loudness, --loudness-history, --loudness-plot and --normalized-audio require a sample rate of 8000 to 384000 Hz");
        }
        if (opts.integrating_loudness() && !plan.summary_fits_limits) {
            const auto flag = !opts.loudness.empty() ? "--loudness"
                            : !opts.loudness_plot.empty() ? "--loudness-plot" : "--normalized-audio";
            throw UsageError(std::string(flag) + " exceeds 8388608 blocks. Select a shorter interval or use --loudness-history");
        }
        loudness.emplace(outputs, opts, region, wave.rate, routes);
    }
    MatrixFiles matrices(outputs, opts, region, wave.rate);
    const auto noise = noise_input.learn(opts);
    if (region.start || opts.noise_range) reader.seek(region.start);
    const auto frames = region.frames;
    const auto bins = region.bins();
    std::unique_ptr<Heatmap> image;
    auto* chroma_png = outputs.open(opts.chroma_png);
    auto* chroma_plot = outputs.open(opts.chroma_plot);
    auto* mel_png = outputs.open(opts.mel_png);
    auto* mel_plot = outputs.open(opts.mel_plot);
    auto* png = outputs.open(opts.png);
    auto* plot = outputs.open(opts.plot);
    auto* waveform = outputs.open(opts.waveform);
    auto* band_plot = outputs.open(opts.band_plot);
    std::optional<AudioWriter> audio, precise, paired, difference;
    if (auto* out = outputs.open(opts.pair_audio)) paired.emplace(*out, mono.floating(2));
    if (auto* out = outputs.open(opts.difference_audio)) difference.emplace(*out, mono.floating());
    std::optional<ComparisonAudio> comparison_audio;
    if (paired || difference) {
        comparison_audio.emplace(paired ? &*paired : nullptr, difference ? &*difference : nullptr);
    }
    if (auto* out = outputs.open(opts.float_audio)) precise.emplace(*out, mono.floating());
    if (auto* out = outputs.open(opts.audio)) audio.emplace(*out, mono);
    std::optional<AlignedWriter> aligned;
    if (auto* out = outputs.open(opts.aligned_audio)) {
        aligned.emplace(*out, stereo, opts.lag(), opts.invert_right);
    }
    std::optional<BandWriter> band;
    auto* kept = outputs.open(opts.band_audio);
    auto* residual = outputs.open(opts.residual_audio);
    if (kept || residual) band.emplace(kept, residual, mono, opts, region, noise);
    const CsvFiles csv(outputs, opts);
    std::optional<Envelope> envelope;
    if (waveform || csv.envelope) envelope.emplace(region.samples, opts.columns);
    if (png || plot) {
        image = std::make_unique<Heatmap>(frames, region.first_bin, region.last_bin, opts.limits,
                                          opts.display_floor(), opts.log_frequency, opts.ceiling_db);
    }
    std::optional<TrackOverlay> overlay;
    if (opts.overlay_tracks) {
        overlay.emplace(opts.overlay_tracks, opts.track_gap, frames, image->axis().first(), region.last_bin);
    }
    CsvTables tables(csv, opts, wave.rate, region, overlay ? &*overlay : nullptr);
    if (csv.noise) tables.write_noise(noise, opts.robust_noise);
    const auto cue_count = csv.cues ? tables.write_cues(wave.cues) : 0;
    if (csv.channels) reader.enable_meters();
    StoredPeaks true_peaks(wave.channels, opts, routes);
    const bool multi_loudness = loudness && !routes.loudness_weights.empty();
    if (multi_loudness || true_peaks.active()) {
        // Attach after noise learning and selection seeks. Both independent
        // meters observe the same decoded frame before any channel mixing.
        reader.observe_channels([&](const double* frame) {
            if (multi_loudness) loudness->observe(frame);
            true_peaks.add(frame);
        });
    }
    ChannelMeter measured;
    std::optional<ErrorRanges> ranges;
    if (opts.locating_errors()) {
        ranges.emplace(opts.error_gap, [&](const ErrorRange& range) {
            tables.write_error_range(range, reference->start());
        });
    }
    std::optional<ComparisonMeter> error_meter;
    if (opts.measuring_error()) error_meter.emplace(opts.tolerance(), ranges ? &*ranges : nullptr);
    auto* summary_file = outputs.open(opts.summary_file);
    auto* comparison_report = outputs.open(opts.comparison_summary);
    SignalSinks sinks;
    if (envelope) sinks.envelope = &*envelope;
    if (audio) sinks.audio = &*audio;
    if (band) sinks.band = &*band;
    if (aligned) sinks.aligned = &*aligned;
    if (opts.measuring_summary()) sinks.meter = &measured;
    if (error_meter) sinks.error = &*error_meter;
    if (loudness) sinks.loudness = &*loudness;
    if (precise) sinks.precise = &*precise;
    if (comparison_audio) sinks.comparison = &*comparison_audio;
    SignalStream signal(reader, routes.signal, region.samples, reference, sinks);
    const bool framed = process_frames(signal, wave.rate, opts, region, image.get(), csv, tables, matrices);
    matrices.finish();
    signal.finish();
    if (csv.channels || true_peaks.active()) {
        const auto& meters = reader.measure_through(region.start + region.samples);
        if (csv.channels) tables.write_channels(wave, meters);
        true_peaks.finish(region.samples);
        if (csv.true_peaks) tables.write_true_peaks(wave, true_peaks.results());
    }
    if (loudness) loudness->analyze(true_peaks.gain_peak());
    if (ranges) ranges->finish();
    tables.finish();  // Resolve pending detections before writing WAV cues or rendering charts.
    std::optional<NormalizedLevels> rendered;
    if (normalized_output) {
        rendered = write_normalized(*normalized_output, reader, normalized, routes,
                                    opts.loudness_mode == "program", loudness->gain(), tables.mono_cues());
    }
    if (loudness) loudness->finish(rendered);
    if (audio) audio->finish(tables.mono_cues());
    if (precise) precise->finish(tables.mono_cues());
    if (paired) paired->finish(tables.mono_cues());
    if (difference) difference->finish(tables.mono_cues());
    if (band) band->finish(tables.mono_cues());
    if (aligned) aligned->finish(tables.aligned_cues());
    if (band_plot) write_band_plot(band_plot, opts, wave, region, tables.bands());
    if (envelope) {
        const auto& columns = envelope->finish();
        if (csv.envelope) tables.write_envelope(columns);
        if (waveform) write_waveform(waveform, opts, wave, region, columns, tables.wave_annotations());
    }
    if (image) {
        std::ostringstream metadata;
        metadata << "Sweepglass " << version << " | periodic Hann | " << wave.rate << " Hz | FFT "
                 << opts.fft;
        if (opts.window != opts.fft) metadata << " | window " << opts.window;
        metadata << " | hop " << opts.hop << " | " << frames << " frames | "
                 << "samples [" << region.start << ", " << region.start + region.samples
                 << ") | bins " << image->axis().first() << "-" << region.last_bin << " | "
                 << (opts.log_frequency ? "log frequency" : "linear frequency") << " | "
                 << number(opts.display_floor()) << " to " << number(opts.ceiling_db) << " dBFS | channel "
                 << opts.signal_label();
        if (opts.reassign_image) {
            metadata << " | Reassigned | threshold " << number(opts.floor_db) << " dBFS";
        }
        if (plot) begin_plot(plot, opts, wave, region, image->axis());
        PngSink sink(png, plot);
        image->write(sink, metadata.str());
        sink.finish();
        if (plot) {
            const auto traces = overlay ? overlay->finish() : std::vector<Trace>{};
            end_plot(plot, opts, wave, region, image->axis(), traces, tables.plot_annotations());
        }
    }
    const auto write_rms = [&](Output* raw, Output* chart, const Heatmap& grid, PlotLabels scale) {
        std::ostringstream metadata;
        metadata << "Sweepglass " << version << " | periodic Hann | " << wave.rate << " Hz | FFT "
                 << opts.fft << " | window " << opts.window << " | hop " << opts.hop << " | "
                 << frames << " frames | samples [" << region.start << ", " << region.start + region.samples << ") | ";
        if (scale.chroma) {
            metadata << "Pitch class RMS | C through B | A4 " << number(opts.a4_hz)
                     << " Hz | bins " << region.first_bin << "-" << region.last_bin;
        } else {
            const auto& filters = *scale.mel;
            metadata << "Mel RMS | " << filters.size() << " bands | "
                     << number(filters.front().lower_hz) << " to " << number(filters.back().upper_hz) << " Hz";
        }
        metadata << " | " << number(opts.display_floor()) << " to " << number(opts.ceiling_db)
                 << " dBFS | channel " << opts.signal_label();
        if (chart) begin_plot(chart, opts, wave, region, grid.axis(), scale);
        PngSink sink(raw, chart);
        grid.write(sink, metadata.str());
        sink.finish();
        if (chart) end_plot(chart, opts, wave, region, grid.axis(), {}, tables.plot_annotations(), scale);
    };
    if (mel_png || mel_plot) write_rms(mel_png, mel_plot, tables.mel_image(), {&tables.mel_filters(), false});
    if (chroma_png || chroma_plot) write_rms(chroma_png, chroma_plot, tables.chroma_image(), {nullptr, true});
    // A failed tolerance check is a completed measurement. Publish all
    // requested reports first. I/O errors and interruptions take priority.
    int status = 0;
    std::optional<ComparisonStats> errors;
    if (error_meter) {
        errors = error_meter->result();
        if (errors->samples != region.samples) throw std::logic_error("incomplete comparison");
        if (comparison_report) {
            comparison_report->write(comparison_json(opts, wave.rate, region.start, signal.reference_start(), *errors));
        }
        if (opts.check_error && errors->exceeded_samples) status = 3;
    }
    std::string summary;
    if (opts.measuring_summary()) {
        summary = summary_json(opts, wave, region, routes, measured.result(), tables.spectrum());
        if (summary_file) summary_file->write(summary);
    }
    outputs.commit();
    if (opts.summary) {
        json << summary << std::flush;
        if (!json) throw std::runtime_error("cannot write --summary to standard output");
        return status;
    }
    if (!opts.quiet) {
        std::cout << wave.rate << " Hz, " << wave.precision() << ", "
                  << wave.channels << " ch, " << quantity(wave.samples, "sample") << "/channel\n";
        if (opts.pair) {
            std::cout << "Stereo pair " << opts.pair->label() << " uses channels "
                      << routes.pair->left << " and " << routes.pair->right << '\n';
        }
        if (framed) {
            if (opts.window != opts.fft) {
                std::cout << "Hann window " << opts.window << " samples, FFT " << opts.fft << '\n';
            }
            std::cout << quantity(frames, "frame") << " x " << quantity(bins, "bin") << ", "
                      << static_cast<double>(wave.rate) / opts.fft << " Hz/bin, "
                      << 1000.0 * opts.hop / wave.rate << " ms/hop\n";
        }
        if (!framed || region.start || region.samples != wave.samples || region.bins() != opts.fft / 2 + 1) {
            std::cout << "Samples [" << region.start << ", " << region.start + region.samples << ')';
            if (framed) std::cout << ", bins " << region.first_bin << " through " << region.last_bin;
            std::cout << '\n';
        }
        if (tables.mono_cues()) {
            std::cout << (paired ? "Selection WAV " : "Mono WAV ") << quantity(tables.mono_cues()->points().size(), "detected cue") << '\n';
        }
        if (tables.aligned_cues()) {
            std::cout << "Aligned WAV " << quantity(tables.aligned_cues()->points().size(), "detected cue") << '\n';
        }
        if (paired) std::cout << "Stereo IEEE binary64, reference L and input R, "
                              << quantity(region.samples, "sample") << "/channel -> " << opts.pair_audio << '\n';
        if (difference) std::cout << "Mono IEEE binary64, (input - reference) / 2, "
                                  << quantity(region.samples, "sample") << " -> " << opts.difference_audio << '\n';
        if (rendered) {
            std::cout << "Normalized IEEE binary64 " << rendered->channels << " ch, "
                      << *loudness->gain().gain_db << " dB gain, ";
            if (rendered->integrated_lufs) std::cout << *rendered->integrated_lufs << " LUFS, ";
            else std::cout << "no integrated reading, ";
            std::cout << rendered->true_peak_dbtp << " dBTP -> " << opts.normalized_audio << '\n';
        }
        if (precise) std::cout << "Mono IEEE binary64 " << quantity(region.samples, "sample")
                               << " -> " << opts.float_audio << '\n';
        if (audio) std::cout << "Mono PCM32 " << quantity(region.samples, "sample") << " -> " << opts.audio << '\n';
        if (aligned) {
            std::cout << "Aligned stereo PCM32, " << quantity(region.samples - opts.trim(), "sample")
                      << "/channel, lag " << opts.lag()
                      << (opts.invert_right ? ", right inverted" : "") << ", "
                      << quantity(aligned->clipped(), "clipped sample") << " -> " << opts.aligned_audio << '\n';
        }
        if (kept) {
            std::cout << "Band PCM32, bins " << region.first_bin << " through " << region.last_bin
                      << ", " << quantity(band->transforms(), "synthesis frame") << ", "
                      << quantity(band->clipped(), "clipped sample") << " -> " << opts.band_audio << '\n';
        }
        if (residual) {
            std::cout << "Residual PCM32, " << quantity(region.samples, "sample") << ", "
                      << quantity(band->residual_clipped(), "clipped sample")
                      << " -> " << opts.residual_audio << '\n';
        }
        if (band_plot) std::cout << "Band chart SVG -> " << opts.band_plot << '\n';
        if (waveform) std::cout << "Waveform SVG -> " << opts.waveform << '\n';
        const auto report = [](std::uint64_t count, const char* unit, const std::filesystem::path& path) {
            std::cout << quantity(count, unit) << " -> " << path << '\n';
        };
        if (opts.noise_range) {
            const auto ref = *opts.noise_range;
            if (!opts.noise_file.empty()) std::cout << "External " << opts.noise_channel.label() << " / ";
            std::cout << "Noise reference [" << ref.start << ", " << ref.end << "), "
                      << quantity(ref.frames(opts.window, opts.hop), "frame");
            if (opts.robust_noise) std::cout << ", robust block median";
            if (band) std::cout << ", factor " << opts.noise_factor << ", limit " << opts.reduction_db << " dB";
            std::cout << '\n';
        }
        if (!opts.loudness.empty()) std::cout << "Loudness JSON -> " << opts.loudness << '\n';
        if (!opts.loudness_plot.empty()) std::cout << "Loudness SVG -> " << opts.loudness_plot << '\n';
        if (!opts.loudness_history.empty()) report(loudness->rows(), "loudness row", opts.loudness_history);
        if (summary_file) std::cout << "Summary JSON -> " << opts.summary_file << '\n';
        if (!opts.matrix.empty()) std::cout << "Amplitude NPY -> " << opts.matrix << '\n';
        if (!opts.features_npz.empty()) std::cout << "Feature NPZ -> " << opts.features_npz << '\n';
        if (!opts.npz.empty()) std::cout << "Spectral NPZ -> " << opts.npz << '\n';
        if (!opts.complex_matrix.empty()) std::cout << "Complex NPY -> " << opts.complex_matrix << '\n';
        if (errors) {
            std::cout << "Compared " << quantity(errors->samples, "sample") << ", "
                      << quantity(errors->changed_samples, "difference") << ", peak "
                      << number(errors->difference_peak) << " at offset " << errors->peak_offset;
            if (opts.check_error || opts.error_limit) {
                std::cout << ", " << errors->exceeded_samples << " over " << number(opts.tolerance());
                if (opts.check_error) std::cout << (status == 3 ? " (failed)" : " (passed)");
            }
            if (comparison_report) std::cout << " -> " << opts.comparison_summary;
            std::cout << '\n';
        }
        if (csv.error_ranges) report(tables.error_range_count(), "error range", opts.error_ranges_csv);
        if (csv.error_labels) report(tables.error_range_count(), "error label", opts.error_labels);
        if (csv.comparison) report(bins, "comparison bin", opts.comparison_csv);
        if (csv.comparison_frames) report(frames, "comparison frame", opts.comparison_frames_csv);
        if (csv.noise) report(bins, "noise bin", opts.noise_csv);
        if (csv.cues) report(cue_count, "cue", opts.cue_csv);
        if (opts.mark_cues) {
            const auto marks = wave.cues.count(region.start, region.start + region.samples);
            std::cout << quantity(marks, "WAV cue") << " marked\n";
        }
        if (csv.envelope) report(envelope->finish().size(), "envelope row", opts.envelope_csv);
        if (chroma_plot) std::cout << "Chroma SVG -> " << opts.chroma_plot << '\n';
        if (chroma_png) {
            const auto shape = tables.chroma_image().size();
            std::cout << "Chroma PNG " << shape.width << " x " << shape.height << " -> " << opts.chroma_png << '\n';
        }
        if (mel_plot) std::cout << "Mel SVG -> " << opts.mel_plot << '\n';
        if (mel_png) {
            const auto shape = tables.mel_image().size();
            std::cout << "Mel PNG " << shape.width << " x " << shape.height << " -> " << opts.mel_png << '\n';
        }
        if (plot) std::cout << "SVG plot -> " << opts.plot << '\n';
        if (png) std::cout << "PNG " << image->size().width << " x " << image->size().height
                             << " -> " << opts.png << '\n';
        if (csv.tracks) report(tables.track_count(), "track", opts.track_csv);
        if (csv.peaks) report(tables.peak_count(), "peak", opts.peak_csv);
        if (csv.flux) report(frames, "flux row", opts.flux_csv);
        if (csv.onsets) report(tables.onset_count(), "onset", opts.onset_csv);
        if (csv.onset_labels) report(tables.onset_count(), "onset label", opts.onset_labels);
        if (opts.mark_onsets && !csv.onsets && !csv.onset_labels) {
            std::cout << quantity(tables.onset_count(), "onset") << " marked\n";
        }
        if (csv.events) report(tables.event_count(), "event", opts.event_csv);
        if (csv.labels) report(tables.event_count(), "label", opts.labels);
        if (opts.mark_events && !csv.events && !csv.labels) {
            std::cout << quantity(tables.event_count(), "event") << " marked\n";
        }
        if (csv.channels) report(wave.channels, "channel row", opts.channel_csv);
        if (csv.true_peaks) report(wave.channels, "true peak row", opts.true_peak_csv);
        if (csv.coherence) report(bins, "coherence bin", opts.coherence_csv);
        if (csv.delay) report(frames, "delay row", opts.delay_csv);
        if (csv.stereo) report(frames, "stereo row", opts.stereo_csv);
        if (csv.harmonics) {
            std::cout << count_product(frames, opts.harmonic_count) << " harmonic rows -> "
                      << opts.harmonic_csv << '\n';
        }
        if (csv.midi) {
            std::cout << quantity(tables.midi().written(), "MIDI note") << ", " << tables.midi().skipped()
                      << " skipped -> " << opts.midi << '\n';
        }
        if (csv.notes) report(tables.note_count(), "note", opts.note_csv);
        if (csv.note_labels) report(tables.note_count(), "note label", opts.note_labels);
        if (csv.chords) report(tables.chord_count(), "chord", opts.chord_csv);
        if (csv.chord_labels) report(tables.chord_count(), "chord label", opts.chord_labels);
        if (csv.triads) report(frames, "triad row", opts.triad_csv);
        if (csv.chroma) report(frames, "chroma row", opts.chroma_csv);
        if (csv.pitch) report(frames, "pitch row", opts.pitch_csv);
        if (csv.features) report(frames, "feature row", opts.feature_csv);
        if (csv.bands) report(tables.band_count(), "band", opts.bands_csv);
        if (csv.mfcc) report(frames, "MFCC row", opts.mfcc_csv);
        if (csv.mfcc_deltas) report(frames, "MFCC delta row", opts.mfcc_deltas);
        if (csv.mel) std::cout << count_product(frames, opts.mel_bands)
                               << " Mel rows -> " << opts.mel_csv << '\n';
        if (csv.psd) report(bins, "PSD bin", opts.psd_csv);
        if (csv.bins) std::cout << count_product(frames, bins)
                                << (frames == 1 && bins == 1 ? " bin -> " : " bins -> ")
                                << opts.spectrum_csv << '\n';
    }
    return status;
}

}  // namespace
}  // namespace sweepglass

int main(int argc, char** argv) {
    try {
        const auto options = sweepglass::parse_options(argc, argv);
        if (options.action == sweepglass::Action::help) {
            sweepglass::print_help(options.help_topic);
        } else if (options.action == sweepglass::Action::find) {
            sweepglass::find_options(options.help_topic);
        } else if (options.action == sweepglass::Action::show_version) {
            std::cout << "sweepglass " << sweepglass::version << '\n';
        } else {
            sweepglass::install_signal_handlers();
            if (options.batch) return sweepglass::run_batch(options, sweepglass::run);
            sweepglass::OutputSet outputs(options.input, options.outputs(), options.force,
                                          options.noise_file, options.reference);
            return sweepglass::run(options, outputs, std::cout);
        }
        return 0;
    } catch (const sweepglass::Interrupted& stop) {
        std::cerr << "sweepglass: interrupted before publishing current outputs\n";
        return 128 + stop.signal;
    } catch (const sweepglass::UsageError& e) {
        std::cerr << "sweepglass: " << e.what() << "\nRun sweepglass --help for usage.\n";
        return 2;
    } catch (const std::exception& e) {
        std::cerr << "sweepglass: " << e.what() << '\n';
        return 1;
    }
}
