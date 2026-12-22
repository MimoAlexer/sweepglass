#include "csv.hpp"
#include "interrupt.hpp"
#include "audio_clip.hpp"
#include "features.hpp"
#include "numeric.hpp"
#include "stereo.hpp"
#include "triad.hpp"
#include "frame_comparison.hpp"

#include <algorithm>
#include <array>
#include <charconv>
#include <cmath>
#include <cstring>
#include <limits>
#include <numeric>
#include <stdexcept>
#include <string_view>
#include <type_traits>

namespace sweepglass {
namespace {

constexpr char columns[] = "frame,start_sample,time_s,bin,frequency_hz,amplitude,dbfs";
constexpr char estimated[] = ",estimated_hz,estimated_amplitude,estimated_dbfs";

// Format each line in one buffer. The wide delta table may have up to
// 512 floating-point fields in addition to frame and time coordinates.
template<std::size_t Capacity>
class CsvRow {
public:
    template<typename... Args>
    void add(Args... values) {
        (field(values), ...);
    }

    void finish(Output* out) {
        append('\n');
        out->write(data_.data(), size_);
    }

private:
    std::array<char, Capacity> data_;
    std::size_t size_ = 0;
    bool first_ = true;

    void append(char c) {
        if (size_ == data_.size()) throw std::logic_error("CSV row overflow");
        data_[size_++] = c;
    }
    void separator() {
        if (first_) first_ = false;
        else append(',');
    }
    void value(std::string_view text) {
        if (text.size() > data_.size() - size_) throw std::logic_error("CSV row overflow");
        if (!text.empty()) std::memcpy(data_.data() + size_, text.data(), text.size());
        size_ += text.size();
    }

    template<typename T, std::enable_if_t<std::is_arithmetic_v<T>, int> = 0>
    void field(T x) {
        separator();
        auto* const base = data_.data();
        const auto result = std::to_chars(base + size_, base + data_.size(), x);
        if (result.ec != std::errc{}) throw std::logic_error("CSV number overflow");
        size_ = static_cast<std::size_t>(result.ptr - base);
    }
    void field(std::string_view text) {
        separator();
        value(text);
    }
    void field(std::optional<double> x) {
        if (x) field(*x);
        else separator();
    }
};

using Row = CsvRow<768>;
using CoefficientRow = CsvRow<32 * (3 + 256)>;
using DeltaRow = CsvRow<32 * (3 + 2 * 256)>;

// Twelve digits after the decimal preserve single samples even at the
// maximum 32-bit rate. Long division avoids rounding large absolute times
// through double or overflowing the product of a count and a power of ten.
std::string label_seconds(std::uint64_t samples, unsigned sample_rate, unsigned quarter = 0) {
    // Only the remainder is expanded to a 4x grid, keeping late RF64
    // positions exact without overflowing the 64-bit sample index.
    auto whole = samples / sample_rate;
    auto remainder = (samples % sample_rate) * 4 + quarter;
    const auto rate = std::uint64_t{4} * sample_rate;
    std::uint64_t fraction = 0;
    for (unsigned i = 0; i < 12; ++i) {
        remainder *= 10;
        fraction = fraction * 10 + remainder / rate;
        remainder %= rate;
    }
    if (remainder * 2 >= rate) ++fraction;
    if (fraction == 1000000000000ULL) {
        ++whole;
        fraction = 0;
    }
    const auto digits = std::to_string(fraction);
    return std::to_string(whole) + '.' + std::string(12 - digits.size(), '0') + digits;
}

void measured(Row& row, std::uint64_t frame, std::uint64_t start, unsigned fft, unsigned window,
              unsigned rate, std::size_t bin, double amplitude) {
    const double time = static_cast<double>(start + window / 2) / rate;
    const double hz = static_cast<double>(bin) * rate / fft;
    const double db = dbfs(amplitude);
    row.add(frame, start, time, bin, hz, amplitude, db);
}

void coordinates(Row& row, const ReassignedFrame* frame, std::size_t bin,
                 std::uint64_t start, unsigned rate) {
    if (!frame) return;
    const auto point = frame->at(bin);
    if (point.valid) {
        const auto seconds = (static_cast<double>(start) + point.sample_offset) / rate;
        row.add(point.sample_offset, seconds, point.frequency_hz);
    } else {
        row.add("", "", "");
    }
}

}  // namespace

CsvFiles::CsvFiles(OutputSet& outputs, const Options& opts)
    : noise(outputs.open(opts.noise_csv)), cues(outputs.open(opts.cue_csv)), peaks(outputs.open(opts.peak_csv)), bins(outputs.open(opts.spectrum_csv)),
      features(outputs.open(opts.feature_csv)), tracks(outputs.open(opts.track_csv)),
      pitch(outputs.open(opts.pitch_csv)), notes(outputs.open(opts.note_csv)),
      note_labels(outputs.open(opts.note_labels)), midi(outputs.open(opts.midi)),
      harmonics(outputs.open(opts.harmonic_csv)),
      stereo(outputs.open(opts.stereo_csv)),
      delay(outputs.open(opts.delay_csv)), coherence(outputs.open(opts.coherence_csv)),
      comparison(outputs.open(opts.comparison_csv)), comparison_frames(outputs.open(opts.comparison_frames_csv)),
      error_ranges(outputs.open(opts.error_ranges_csv)), error_labels(outputs.open(opts.error_labels)),
      flux(outputs.open(opts.flux_csv)), onsets(outputs.open(opts.onset_csv)), onset_labels(outputs.open(opts.onset_labels)),
      events(outputs.open(opts.event_csv)),
      labels(outputs.open(opts.labels)),
      psd(outputs.open(opts.psd_csv)), bands(outputs.open(opts.bands_csv)), mel(outputs.open(opts.mel_csv)),
      chroma(outputs.open(opts.chroma_csv)),
      triads(outputs.open(opts.triad_csv)),
      chords(outputs.open(opts.chord_csv)), chord_labels(outputs.open(opts.chord_labels)),
      mfcc(outputs.open(opts.mfcc_csv)),
      mfcc_deltas(outputs.open(opts.mfcc_deltas)),
      features_npz(outputs.open(opts.features_npz)),
      channels(outputs.open(opts.channel_csv)), true_peaks(outputs.open(opts.true_peak_csv)),
      envelope(outputs.open(opts.envelope_csv)) {}

CsvTables::CsvTables(CsvFiles files, const Options& opts, unsigned rate, const Selection& region,
                     TrackOverlay* overlay)
    : files_(files), overlay_(overlay), refine_(opts.refine), fft_(opts.fft), window_(opts.window), hop_(opts.hop),
      rate_(rate), region_(region), cue_source_(opts.embed_cues) {
    if (cue_source_ != CueSource::none) {
        if (opts.writing_selection()) {
            mono_cues_.emplace(region.start, region.samples);
        }
        if (!opts.aligned_audio.empty()) {
            aligned_cues_.emplace(aligned_start(opts, region), region.samples - opts.trim());
        }
    }
    if (opts.measuring_chroma()) {
        chroma_.emplace(fft_, rate_, region.first_bin, region.last_bin, window_, opts.a4_hz);
    }
    if (opts.measuring_triads()) triad_db_ = opts.triad_db;
    if (opts.collecting_chords()) chords_.emplace(opts.chord_gap, opts.chord_min);
    if (files_.chords) {
        files_.chords->write("chord_id,chord,root,quality,first_frame,last_frame,detected_frames,"
                            "start_sample,end_sample_exclusive,start_s,end_s,duration_s,"
                            "mean_coverage,mean_margin,mean_weakest\n");
    }
    if (files_.triads) {
        files_.triads->write("frame,start_sample,time_s,power,detected,root,quality,chord,coverage,margin,weakest\n");
    }
    if (opts.drawing_chroma()) {
        chroma_grid_.emplace(region.frames, 0, 11, opts.limits, opts.display_floor(), false, opts.ceiling_db);
        chroma_rms_.resize(12);
    }
    if (files_.chroma) {
        files_.chroma->write("frame,start_sample,time_s,power,dominant,share,"
                             "C,C_sharp,D,D_sharp,E,F,F_sharp,G,G_sharp,A,A_sharp,B\n");
    }
    if (opts.using_mel()) {
        mel_.emplace(fft_, rate_, region.first_bin, region.last_bin, window_, opts.mel_bands);
    }
    if (opts.drawing_mel()) {
        mel_grid_.emplace(region.frames, 0, opts.mel_bands - 1, opts.limits,
                          opts.display_floor(), false, opts.ceiling_db);
        mel_rms_.resize(opts.mel_bands);
    }
    if (opts.using_mfcc()) mfcc_.emplace(opts.mel_bands, opts.mfcc_count, opts.mfcc_floor_db);
    if (files_.mfcc) {
        std::string header = "frame,start_sample,time_s";
        for (unsigned k = 0; k < opts.mfcc_count; ++k) header += ",c" + std::to_string(k);
        files_.mfcc->write(header + "\n");
    }
    if (files_.mfcc_deltas) {
        std::string header = "frame,start_sample,time_s";
        for (const char* prefix : {",d", ",dd"}) {
            for (unsigned k = 0; k < opts.mfcc_count; ++k) header += prefix + std::to_string(k);
        }
        files_.mfcc_deltas->write(header + "\n");
    }
    if (files_.features_npz) {
        feature_archive_.emplace(*files_.features_npz, opts, region, rate, mel_->filters());
    }
    if (opts.using_deltas()) {
        deltas_.emplace(opts.mfcc_count, opts.delta_radius,
                        [this](std::uint64_t frame, const auto& delta, const auto& acceleration) {
            if (feature_archive_) feature_archive_->emit(frame, delta, acceleration);
            if (!files_.mfcc_deltas) return;
            const auto start = region_.start + frame * hop_;
            DeltaRow row;
            row.add(frame, start, static_cast<double>(start + window_ / 2) / rate_);
            for (double value : delta) row.add(value);
            for (double value : acceleration) row.add(value);
            row.finish(files_.mfcc_deltas);
        });
    }
    if (files_.mel) {
        files_.mel->write("frame,start_sample,time_s,band,lower_hz,center_hz,upper_hz,bins,power,rms,rms_dbfs\n");
    }
    if (files_.true_peaks) {
        files_.true_peaks->write("channel,speaker,start_sample,end_sample_exclusive,samples,"
                                 "sample_peak,sample_peak_dbfs,sample_peak_sample,true_peak,true_peak_dbtp,"
                                 "true_peak_sample,true_peak_quarter,true_peak_time_s,over_full_scale\n");
    }
    if (files_.channels) {
        files_.channels->write("channel,speaker,start_sample,end_sample_exclusive,samples,minimum,"
                                "maximum,dc_offset,rms,rms_dbfs,ac_rms,peak,peak_dbfs,peak_sample,"
                                "crest_db,zero_samples,negative_rail_samples,positive_rail_samples,"
                                "longest_rail_run\n");
    }
    if (opts.measuring_bands()) {
        bands_.emplace(fft_, rate_, region_.first_bin, region_.last_bin, window_, opts.bands_per_octave);
    }
    if (files_.bands) {
        files_.bands->write("band_index,center_hz,lower_hz,upper_hz,first_bin,last_bin,bins,frames,"
                            "mean_power,rms,rms_dbfs,max_power,max_frame,max_time_s\n");
    }
    if (opts.measuring_summary() || files_.psd) {
        // Aggregate peak picking compares against neighbors beyond the crop.
        psd_.emplace(fft_, rate_, opts.measuring_summary() ? 0u : region_.first_bin,
                     opts.measuring_summary() ? fft_ / 2 : region_.last_bin, window_);
    }
    if (files_.psd) {
        files_.psd->write("bin,frequency_hz,bin_width_hz,frames,mean_power,psd_per_hz,"
                          "psd_dbfs_hz,max_amplitude,max_frame,max_time_s\n");
    }
    if (opts.measuring_flux()) {
        flux_.emplace(fft_, window_, region_.first_bin, region_.last_bin);
        constexpr auto header = "frame,start_sample,time_s,rise,rise_dbfs,fall,fall_dbfs,"
                                "change,change_dbfs,rise_bin,rise_hz\n";
        if (files_.flux) files_.flux->write(header);
        if (files_.onsets) files_.onsets->write(header);
        if (opts.detecting_onsets()) onsets_.emplace(opts.onset_db, opts.onset_radius);
        if (opts.mark_onsets && opts.plot_strips()) plot_onsets_.emplace(region.frames, true);
        if (opts.mark_onsets && !opts.waveform.empty()) wave_onsets_.emplace(region.samples, false);
    }
    if (opts.detecting_events()) events_.emplace(opts.event_db, opts.event_gap, opts.event_min);
    if (opts.mark_events && opts.plot_strips()) plot_events_.emplace(region.frames);
    if (opts.mark_events && !opts.waveform.empty()) wave_events_.emplace(region.samples);
    if (files_.events) {
        files_.events->write("event_id,first_frame,last_frame,active_frames,start_sample,"
                             "end_sample_exclusive,start_s,end_s,duration_s,mean_band_power,"
                             "peak_frame,peak_band_dbfs,peak_bin,peak_hz\n");
    }
    if (files_.coherence) {
        coherence_.emplace(fft_, rate_, region_.first_bin, region_.last_bin, window_);
        files_.coherence->write("bin,frequency_hz,frames,left_psd_per_hz,right_psd_per_hz,"
                                "cross_real_per_hz,cross_imag_per_hz,coherence,phase_deg\n");
    }
    if (files_.delay || files_.comparison_frames) delay_.emplace(window_, opts.max_lag);
    if (opts.mark_errors) {
        if (opts.plot_strips()) plot_errors_.emplace(region.samples, region.frames, window_, hop_, true);
        if (!opts.waveform.empty()) wave_errors_.emplace(region.samples, region.frames, window_, hop_, false);
    }
    if (files_.error_ranges) {
        files_.error_ranges->write("range_id,start_sample,end_sample_exclusive,reference_start_sample,"
                                   "reference_end_sample_exclusive,start_s,end_s,span_samples,"
                                   "exceeded_samples,peak_sample,reference_peak_sample,difference_peak\n");
    }
    if (files_.comparison_frames) {
        files_.comparison_frames->write("frame,start_sample,reference_start_sample,time_s,reference_time_s,"
            "valid_samples,reference_rms,input_rms,difference_rms,difference_peak,peak_offset,"
            "level_change_db,signal_error_db,correlation,max_lag,lag_samples,lag_ms,lag_correlation,runner_up_abs\n");
    }
    if (files_.delay) {
        files_.delay->write("frame,start_sample,time_s,valid_samples,max_lag,lag_samples,lag_ms,"
                            "correlation,runner_up_abs\n");
    }
    if (files_.stereo) {
        files_.stereo->write("frame,start_sample,time_s,valid_samples,left_rms,right_rms,mid_rms,"
                         "side_rms,correlation,side_fraction\n");
    }
    if (files_.harmonics) {
        fundamental_hz_ = opts.fundamental_hz.value();
        harmonic_count_ = opts.harmonic_count;
        if (region_.samples >= window_) {
            harmonics_.emplace(window_, rate_, fundamental_hz_, harmonic_count_);
        }
        files_.harmonics->write("frame,start_sample,time_s,valid_samples,fundamental_hz,harmonic,"
                                "frequency_hz,amplitude,dbfs,relative_db,dc_offset,residual_rms,thd,thd_db\n");
    }
    if (opts.measuring_pitch()) {
        const double min_hz = 2.0 * rate / window_;
        const double max_hz = rate / 4.0;
        const double low = opts.pitch_low.value_or(min_hz);
        const double high = opts.pitch_high.value_or(max_hz);
        if (low < min_hz || !(low < high) || high > max_hz) {
            throw UsageError("require " + std::to_string(min_hz) + " <= --pitch-low < --pitch-high <= "
                             + std::to_string(max_hz) + " Hz. Increase --window and --fft for lower notes.");
        }
        pitch_.emplace(window_, rate, low, high, opts.pitch_threshold);
        a4_hz_ = opts.a4_hz;
        if (files_.pitch) files_.pitch->write("frame,start_sample,time_s,pitch_hz,clarity,note,cents\n");
        if (opts.collecting_notes()) notes_.emplace(a4_hz_, opts.note_gap, opts.note_min);
        if (files_.midi) midi_.emplace(*files_.midi, rate_, opts.midi_bpm, region_.samples);
        if (files_.notes) {
            files_.notes->write("note_id,note,semitone,first_frame,last_frame,voiced_frames,start_sample,"
                                "end_sample_exclusive,start_s,end_s,duration_s,geometric_hz,mean_cents,mean_clarity\n");
        }
    }
    if (files_.features) {
        files_.features->write("frame,start_sample,time_s,valid_samples,rms,peak,band_power,"
                         "centroid_hz,bandwidth_hz,rolloff_hz,flatness\n");
    }
    if (refine_ || opts.tracking()) estimator_.emplace(opts.fft, opts.window);
    if (opts.tracking()) tracker_.emplace(opts.track_step, opts.track_gap);
    const std::string headers(columns);
    const std::string phase = opts.phase ? ",phase_rad,instant_hz" : "";
    const std::string coords = opts.reassign
        ? ",reassigned_offset_samples,reassigned_time_s,reassigned_hz" : "";
    if (files_.peaks) {
        const std::string prominence = opts.prominence_db ? ",prominence_db" : "";
        files_.peaks->write(headers + ",rank" + (refine_ ? estimated : "") + phase + prominence + coords + '\n');
    }
    if (files_.bins) files_.bins->write(headers + phase + coords + '\n');
    if (files_.tracks) {
        files_.tracks->write(headers + ",rank,track_id,point,gap,track_hz,track_amplitude,source\n");
    }
}

void CsvTables::write_error_range(const ErrorRange& range, std::uint64_t ref_start) {
    ++error_range_count_;
    capture(CueSource::errors, error_range_count_, region_.start + range.first);
    capture(CueSource::error_peaks, error_range_count_, region_.start + range.peak_offset);
    if (plot_errors_) plot_errors_->add(range.first, range.last + 1);
    if (wave_errors_) wave_errors_->add(range.first, range.last + 1);
    if (!files_.error_ranges && !files_.error_labels) return;
    const auto first = region_.start + range.first;
    const auto end = region_.start + range.last + 1;
    const auto start_s = label_seconds(first, rate_);
    const auto end_s = label_seconds(end, rate_);
    if (files_.error_ranges) {
        Row row;
        row.add(error_range_count_, first, end, ref_start + range.first, ref_start + range.last + 1,
                start_s, end_s, end - first, range.exceeded, region_.start + range.peak_offset,
                ref_start + range.peak_offset, range.peak);
        row.finish(files_.error_ranges);
    }
    if (files_.error_labels) {
        files_.error_labels->write(start_s + '\t' + end_s + "\tDifference " + std::to_string(error_range_count_) + '\n');
    }
}

void CsvTables::write_comparison_frame(std::uint64_t frame, std::uint64_t start, std::uint64_t ref_start,
                                       const std::vector<double>& reference, const std::vector<double>& input,
                                       std::size_t valid) {
    const auto difference = compare_frame(reference, input, valid);
    const auto delay = delay_->measure(reference, input, valid);
    const auto center = [&](std::uint64_t index) { return static_cast<double>(index + window_ / 2) / rate_; };
    Row row;
    row.add(frame, start, ref_start, center(start), center(ref_start), valid, difference.reference_rms,
            difference.input_rms, difference.difference_rms, difference.difference_peak, difference.peak_offset,
            difference.level_change_db, difference.signal_error_db, difference.correlation, delay.limit);
    if (delay.lag) row.add(*delay.lag, 1000.0 * *delay.lag / rate_);
    else row.add("", "");
    row.add(delay.correlation, delay.runner_up);
    row.finish(files_.comparison_frames);
}

void CsvTables::write_comparison(const Comparison& comparison) {
    if (comparison.frames() != region_.frames) throw std::logic_error("incomplete spectral comparison");
    files_.comparison->write("bin,frequency_hz,frames,reference_psd_per_hz,input_psd_per_hz,"
                             "difference_psd_per_hz,change_db,coherence,phase_deg\n");
    const double step = static_cast<double>(rate_) / fft_;
    for (unsigned k = region_.first_bin; k <= region_.last_bin; ++k) {
        if (k % 1024 == 0) check_interrupted();
        const auto item = comparison.at(k);
        Row row;
        row.add(k, k * step, comparison.frames(), item.reference_psd, item.input_psd,
                item.difference_psd, item.change_db, item.coherence, item.phase_deg);
        row.finish(files_.comparison);
    }
}

void CsvTables::write_noise(const std::vector<double>& raw_power, bool robust) {
    files_.noise->write(robust ? "bin,frequency_hz,median_block_power,rms,rms_dbfs\n"
                               : "bin,frequency_hz,mean_power,rms,rms_dbfs\n");
    // Parseval normalization for one-sided power with a periodic Hann.
    const double denominator = static_cast<double>(fft_) * (3.0 * window_ / 8.0);
    for (auto k = region_.first_bin; k <= region_.last_bin; ++k) {
        const double sides = k == 0 || k == fft_ / 2 ? 1 : 2;
        const double power = sides * raw_power.at(k) / denominator;
        const double rms = std::sqrt(power);
        Row row;
        row.add(k, static_cast<double>(k) * rate_ / fft_, power, rms, dbfs(rms));
        row.finish(files_.noise);
    }
}

std::size_t CsvTables::write_cues(const CueTable& cues) {
    files_.cues->write("cue_id,sample,time_s,selection_sample,selection_time_s,position\n");
    std::size_t count = 0;
    for (const auto& cue : cues.points()) {
        if (cue.sample < region_.start) continue;
        if (cue.sample > region_.start + region_.samples) break;
        const auto local = cue.sample - region_.start;
        Row row;
        row.add(cue.id, cue.sample, static_cast<double>(cue.sample) / rate_, local,
                static_cast<double>(local) / rate_, cue.position);
        row.finish(files_.cues);
        ++count;
    }
    return count;
}

void CsvTables::write_envelope(const std::vector<EnvelopeBin>& bins) {
    files_.envelope->write("column,start_sample,end_sample_exclusive,samples,minimum,minimum_sample,"
                           "maximum,maximum_sample,dc_offset,rms\n");
    const auto s = region_.start;
    for (std::size_t i = 0; i < bins.size(); ++i) {
        const auto& b = bins[i];
        Row row;
        row.add(i, s + b.start, s + b.end, b.end - b.start, b.minimum, s + b.minimum_index,
                b.maximum, s + b.maximum_index, b.dc_offset, b.rms);
        row.finish(files_.envelope);
    }
}

void CsvTables::write_true_peaks(const WaveInfo& wave, const std::vector<TruePeakStats>& meters) {
    if (meters.size() != wave.channels) throw std::logic_error("missing peak measurements");
    for (unsigned c = 0; c < wave.channels; ++c) {
        const auto& stats = meters[c];
        if (stats.samples != region_.samples) throw std::logic_error("incomplete peak measurements");
        const auto peak = region_.start + stats.true_peak_index;
        Row row;
        row.add(c + 1, speaker_name(wave.channel_mask, c + 1), region_.start,
                region_.start + stats.samples, stats.samples, stats.sample_peak,
                dbfs(stats.sample_peak), region_.start + stats.sample_peak_index,
                stats.true_peak, dbfs(stats.true_peak), peak, stats.quarter,
                label_seconds(peak, rate_, stats.quarter), stats.true_peak > 1 ? 1 : 0);
        row.finish(files_.true_peaks);
    }
}

void CsvTables::write_channels(const WaveInfo& wave, const std::vector<ChannelMeter>& meters) {
    if (meters.size() != wave.channels) throw std::logic_error("missing channel measurements");
    for (unsigned c = 0; c < wave.channels; ++c) {
        const auto stats = meters[c].result();
        if (stats.samples != region_.samples) throw std::logic_error("incomplete channel measurements");
        std::optional<double> crest;
        if (stats.rms > 0.0) crest = dbfs(stats.peak / stats.rms);
        Row row;
        row.add(c + 1, speaker_name(wave.channel_mask, c + 1), region_.start,
                region_.start + region_.samples, stats.samples, stats.minimum, stats.maximum,
                stats.dc_offset, stats.rms, dbfs(stats.rms), stats.ac_rms, stats.peak,
                dbfs(stats.peak), region_.start + stats.peak_index, crest, stats.zero_samples,
                stats.negative_rail_samples, stats.positive_rail_samples, stats.longest_rail_run);
        row.finish(files_.channels);
    }
}

void CsvTables::write_peaks(std::uint64_t frame, std::uint64_t start,
                            const std::vector<double>& amplitudes, const std::vector<Peak>& ranked,
                            const std::vector<PhaseBin>* phase, const PeakFilter* prominence,
                            const ReassignedFrame* reassigned) {
    // Estimate once. The track table can use sub-bin locations independently
    // of the optional extra columns in the peak table.
    std::vector<Detection> detections;
    std::vector<bool> fitted;
    if (tracker_) {
        detections.reserve(ranked.size());
        fitted.reserve(ranked.size());
    }
    for (std::size_t i = 0; i < ranked.size(); ++i) {
        const auto& peak = ranked[i];
        std::optional<Estimate> estimate;
        if (estimator_ && region_.samples >= window_) estimate = estimator_->estimate(amplitudes, peak.bin);
        const double bin = static_cast<double>(peak.bin) + (estimate ? estimate->offset : 0.0);
        const double amplitude = estimate ? estimate->amplitude : peak.amplitude;
        if (tracker_) {
            detections.push_back({bin, amplitude});
            fitted.push_back(estimate.has_value());
        }
        if (!files_.peaks) continue;
        Row row;
        measured(row, frame, start, fft_, window_, rate_, peak.bin, peak.amplitude);
        row.add(i + 1);
        if (refine_) {
            if (estimate) row.add(bin * rate_ / fft_, amplitude, dbfs(amplitude));
            else row.add("", "", "");
        }
        if (phase) row.add((*phase)[peak.bin].phase_rad, (*phase)[peak.bin].instant_hz);
        if (prominence) row.add(prominence->prominence_db(peak.bin));
        coordinates(row, reassigned, peak.bin, start, rate_);
        row.finish(files_.peaks);
    }
    if (ranked.size() > std::numeric_limits<std::uint64_t>::max() - peak_count_) {
        throw std::overflow_error("peak count exceeds 64 bits");
    }
    peak_count_ += ranked.size();

    if (!tracker_) return;
    // Empty frames advance gap counters even when no CSV row is emitted.
    const auto links = tracker_->update(detections);
    if (overlay_) overlay_->update(frame, detections, links);
    if (!files_.tracks) return;
    for (std::size_t i = 0; i < links.size(); ++i) {
        const auto& link = links[i];
        track_count_ = std::max(track_count_, link.id);
        Row row;
        measured(row, frame, start, fft_, window_, rate_, ranked[i].bin, ranked[i].amplitude);
        row.add(i + 1, link.id, link.point, link.gap, detections[i].bin * rate_ / fft_,
                detections[i].amplitude, fitted[i] ? "estimated" : "bin");
        row.finish(files_.tracks);
    }
}

void CsvTables::update_coherence(const std::vector<std::complex<double>>& left,
                                  const std::vector<std::complex<double>>& right) {
    coherence_->update(left, right);
}

void CsvTables::write_pair(std::uint64_t frame, std::uint64_t start,
                           const std::vector<double>& left, const std::vector<double>& right,
                           std::size_t valid) {
    const double time = static_cast<double>(start + window_ / 2) / rate_;
    if (files_.stereo) {
        const auto stats = stereo_features(left, right, valid);
        Row row;
        row.add(frame, start, time, valid, stats.left_rms, stats.right_rms,
                stats.mid_rms, stats.side_rms, stats.correlation, stats.side_fraction);
        row.finish(files_.stereo);
    }
    if (files_.delay) {
        const auto estimate = delay_->measure(left, right, valid);
        Row row;
        row.add(frame, start, time, valid, estimate.limit);
        if (estimate.lag) row.add(*estimate.lag, 1000.0 * *estimate.lag / rate_);
        else row.add("", "");
        row.add(estimate.correlation, estimate.runner_up);
        row.finish(files_.delay);
    }
}

void CsvTables::write_metrics(std::uint64_t frame, std::uint64_t start,
                              const std::vector<double>& samples, std::size_t valid,
                              const std::vector<double>& amplitudes) {
    const auto first = region_.first_bin, last = region_.last_bin;
    double power;
    if (files_.features) {
        const auto f = features(samples, valid, amplitudes, rate_, first, last);
        const double time = static_cast<double>(start + window_ / 2) / rate_;
        Row row;
        row.add(frame, start, time, valid, f.rms, f.peak, f.band_power,
                f.centroid_hz, f.bandwidth_hz, f.rolloff_hz, f.flatness);
        row.finish(files_.features);
        power = f.band_power;
    } else {
        power = band_power(amplitudes, first, last, window_);
    }
    if (events_) {
        const auto strongest = std::max_element(amplitudes.begin() + first, amplitudes.begin() + last + 1);
        const auto bin = static_cast<unsigned>(strongest - amplitudes.begin());
        if (const auto event = events_->update(power, bin)) write_event(*event);
    }
}

void CsvTables::capture(CueSource source, std::uint64_t id, std::uint64_t sample) {
    if (source != cue_source_) return;
    if (mono_cues_) mono_cues_->add(id, sample);
    if (aligned_cues_) aligned_cues_->add(id, sample);
}

void CsvTables::write_event(const Event& event) {
    const auto first = region_.boundary(event.first_frame, window_, hop_);
    const auto end = region_.boundary(event.last_frame + 1, window_, hop_);
    const auto seconds = [this](std::uint64_t count) { return static_cast<double>(count) / rate_; };
    const double hz = static_cast<double>(event.peak_bin) * rate_ / fft_;
    ++event_count_;
    capture(CueSource::events, event_count_, first);
    if (plot_events_) plot_events_->add(event.first_frame, event.last_frame + 1);
    if (wave_events_) wave_events_->add(first - region_.start, end - region_.start);
    if (files_.labels) {
        files_.labels->write(label_seconds(first, rate_) + '\t' + label_seconds(end, rate_)
                             + "\tEvent " + std::to_string(event_count_) + " (" + number(hz) + " Hz)\n");
    }
    if (!files_.events) return;
    Row row;
    row.add(event_count_, event.first_frame, event.last_frame, event.active_frames, first, end,
            seconds(first), seconds(end), seconds(end - first), event.mean_band_power,
            event.peak_frame, event.peak_band_dbfs, event.peak_bin, hz);
    row.finish(files_.events);
}

void CsvTables::write_flux(Output* out, std::uint64_t frame, const std::optional<Flux>& flux) {
    const auto start = region_.start + frame * hop_;
    Row row;
    row.add(frame, start, static_cast<double>(start + window_ / 2) / rate_);
    if (flux) {
        const auto change = std::hypot(flux->rise, flux->fall);
        row.add(flux->rise, dbfs(flux->rise), flux->fall, dbfs(flux->fall), change, dbfs(change));
        if (flux->rise > 0) row.add(flux->rise_bin, static_cast<double>(flux->rise_bin) * rate_ / fft_);
        else row.add("", "");
    } else {
        row.add("", "", "", "", "", "", "", "");
    }
    row.finish(out);
}

void CsvTables::write_onset(const Onset& onset) {
    ++onset_count_;
    const auto center = onset.frame * hop_ + window_ / 2;
    capture(CueSource::onsets, onset_count_, region_.start + center);
    if (plot_onsets_) plot_onsets_->add(onset.frame, onset.flux);
    if (wave_onsets_) wave_onsets_->add(center, onset.flux);
    if (files_.onset_labels) {
        const auto time = label_seconds(region_.start + center, rate_);
        const double hz = static_cast<double>(onset.flux.rise_bin) * rate_ / fft_;
        files_.onset_labels->write(time + '\t' + time + "\tOnset " + std::to_string(onset_count_)
                                   + " (" + number(hz) + " Hz)\n");
    }
    if (files_.onsets) write_flux(files_.onsets, onset.frame, onset.flux);
}

void CsvTables::finish() {
    if (chords_) {
        if (const auto span = chords_->finish()) write_chord(*span);
    }
    if (deltas_) deltas_->finish();
    if (feature_archive_) feature_archive_->finish();
    if (notes_) {
        if (const auto note = notes_->finish()) write_note(*note);
        if (midi_) midi_->finish();
    }
    if (onsets_) {
        while (const auto onset = onsets_->finish()) write_onset(*onset);
    }
    if (events_) {
        if (const auto event = events_->finish()) write_event(*event);
    }
    if (coherence_) {
        const double width = static_cast<double>(rate_) / fft_;
        for (auto k = region_.first_bin; k <= region_.last_bin; ++k) {
            const auto item = coherence_->at(k);
            Row row;
            row.add(k, k * width, coherence_->frames(), item.left_psd, item.right_psd,
                    item.cross_real, item.cross_imag, item.coherence, item.phase_deg);
            row.finish(files_.coherence);
        }
    }
    if (files_.bands) {
        for (std::size_t i = 0; i < bands_->size(); ++i) {
            const auto band = bands_->at(i);
            const auto center = region_.start + band.max_frame * hop_ + window_ / 2;
            const double rms = std::sqrt(band.mean_power);
            Row row;
            if (band.index) row.add(*band.index, band.center_hz, band.lower_hz, band.upper_hz);
            else row.add("", 0, "", "");
            row.add(band.first_bin, band.last_bin, band.last_bin - band.first_bin + 1,
                    bands_->frames(), band.mean_power, rms, dbfs(rms), band.max_power,
                    band.max_frame, static_cast<double>(center) / rate_);
            row.finish(files_.bands);
        }
    }
    if (files_.psd) {
        const double width = static_cast<double>(rate_) / fft_;
        for (auto k = region_.first_bin; k <= region_.last_bin; ++k) {
            const auto summary = psd_->at(k);
            const auto center = region_.start + summary.max_frame * hop_ + window_ / 2;
            Row row;
            row.add(k, k * width, width, psd_->frames(), summary.mean_power,
                    summary.psd_per_hz, summary.psd_dbfs_hz, summary.max_amplitude,
                    summary.max_frame, static_cast<double>(center) / rate_);
            row.finish(files_.psd);
        }
    }
}

void CsvTables::write_harmonics(std::uint64_t frame, std::uint64_t start,
                                const std::vector<double>& samples, std::size_t valid) {
    const double time = static_cast<double>(start + window_ / 2) / rate_;
    std::optional<HarmonicFit> fit;
    std::optional<double> thd, thd_db;
    if (valid == window_) {
        fit = harmonics_->measure(samples);
        const auto& amplitudes = fit->amplitudes;
        // A nearly absent fundamental gives an unstable divisor. Preserve
        // the absolute measurements even when ratios are not meaningful.
        if (amplitudes[0] >= 1e-9) {
            double distortion = 0;
            for (unsigned i = 1; i < harmonic_count_; ++i) {
                distortion = std::hypot(distortion, amplitudes[i]);
            }
            thd = distortion / amplitudes[0];
            thd_db = dbfs(*thd);
        }
    }
    for (unsigned h = 1; h <= harmonic_count_; ++h) {
        Row row;
        row.add(frame, start, time, valid, fundamental_hz_, h, h * fundamental_hz_);
        if (fit) {
            const double amplitude = fit->amplitudes[h - 1];
            std::optional<double> relative;
            if (thd) relative = dbfs(amplitude / fit->amplitudes[0]);
            row.add(amplitude, dbfs(amplitude), relative, fit->dc, fit->residual_rms, thd, thd_db);
        } else {
            row.add("", "", "", "", "", "", "");
        }
        row.finish(files_.harmonics);
    }
}

void CsvTables::write_pitch(std::uint64_t frame, std::uint64_t start,
                            const std::vector<double>& samples, std::size_t valid) {
    std::optional<Pitch> pitch;
    if (valid == window_) pitch = pitch_->analyze(samples);
    if (notes_) {
        if (const auto note = notes_->update(pitch)) write_note(*note);
    }
    if (!files_.pitch) return;
    Row row;
    row.add(frame, start, static_cast<double>(start + window_ / 2) / rate_);
    if (pitch) {
        const auto tuning = tune(pitch->hz, a4_hz_);
        const auto name = note_name(tuning.semitone);
        row.add(pitch->hz, pitch->clarity, std::string_view(name), tuning.cents);
    } else {
        row.add("", "", "", "");
    }
    row.finish(files_.pitch);
}

void CsvTables::write_note(const Note& note) {
    const auto first = region_.boundary(note.first_frame, window_, hop_);
    const auto end = region_.boundary(note.last_frame + 1, window_, hop_);
    ++note_count_;
    capture(CueSource::notes, note_count_, first);
    if (midi_) midi_->note(first - region_.start, end - region_.start, note.semitone);
    if (!files_.note_labels && !files_.notes) return;
    const auto name = note_name(note.semitone);
    if (files_.note_labels) {
        files_.note_labels->write(label_seconds(first, rate_) + '\t' + label_seconds(end, rate_)
                                  + "\tNote " + std::to_string(note_count_) + " (" + name + ")\n");
    }
    if (files_.notes) {
        const auto seconds = [this](std::uint64_t count) { return static_cast<double>(count) / rate_; };
        Row row;
        row.add(note_count_, std::string_view(name), note.semitone, note.first_frame, note.last_frame,
                note.voiced_frames, first, end, seconds(first), seconds(end), seconds(end - first),
                note.geometric_hz, note.mean_cents, note.mean_clarity);
        row.finish(files_.notes);
    }
}

void CsvTables::write_chord(const TriadSpan& span) {
    const auto first = region_.boundary(span.first_frame, window_, hop_);
    const auto end = region_.boundary(span.last_frame + 1, window_, hop_);
    const auto* root = pitch_classes[span.root];
    const std::string name = std::string(root) + (span.minor ? "m" : "");
    ++chord_count_;
    if (files_.chord_labels) {
        files_.chord_labels->write(label_seconds(first, rate_) + '\t' + label_seconds(end, rate_)
                                   + "\tChord " + std::to_string(chord_count_) + " (" + name + ")\n");
    }
    if (files_.chords) {
        const auto seconds = [this](std::uint64_t count) { return static_cast<double>(count) / rate_; };
        Row row;
        row.add(chord_count_, std::string_view(name), root, span.minor ? "minor" : "major",
                span.first_frame, span.last_frame, span.detected_frames, first, end, seconds(first),
                seconds(end), seconds(end - first), span.mean_coverage, span.mean_margin, span.mean_weakest);
        row.finish(files_.chords);
    }
}

void CsvTables::write_chroma(std::uint64_t frame, std::uint64_t start,
                             const std::array<long double, 12>& power) {
    if (chroma_grid_) {
        for (std::size_t i = 0; i < power.size(); ++i) {
            chroma_rms_[i] = static_cast<double>(std::sqrt(power[i]));
        }
        chroma_grid_->add(frame, chroma_rms_);
    }
    if (!files_.chroma && !files_.triads && !chords_) return;
    const auto total = std::accumulate(power.begin(), power.end(), 0.0L);
    const auto center = static_cast<double>(start + window_ / 2) / rate_;
    const auto match = (files_.triads || chords_) ? classify_triad(power, triad_db_) : TriadResult{};
    if (chords_) {
        if (const auto span = chords_->update(match)) write_chord(*span);
    }
    if (files_.triads) {
        Row result;
        result.add(frame, start, center, static_cast<double>(total), match.detected ? 1 : 0);
        if (match.detected) {
            const auto* root = pitch_classes[match.root];
            const std::string name = std::string(root) + (match.minor ? "m" : "");
            result.add(root, match.minor ? "minor" : "major", std::string_view(name));
        } else {
            result.add("", "", "");
        }
        result.add(match.coverage, match.margin, match.weakest);
        result.finish(files_.triads);
    }
    if (!files_.chroma) return;
    Row row;
    row.add(frame, start, center, static_cast<double>(total));
    if (static_cast<double>(total) > 0) {
        const auto strongest = std::max_element(power.begin(), power.end());
        row.add(pitch_classes[static_cast<std::size_t>(strongest - power.begin())], static_cast<double>(*strongest / total));
    } else {
        row.add("", "");
    }
    for (const auto value : power) row.add(static_cast<double>(value));
    row.finish(files_.chroma);
}

void CsvTables::write_mel(std::uint64_t frame, std::uint64_t start,
                          const std::vector<long double>& power) {
    const auto center = static_cast<double>(start + window_ / 2) / rate_;
    if (files_.mel || mel_grid_) {
        for (std::size_t i = 0; i < power.size(); ++i) {
            const auto& filter = mel_->filters()[i];
            const double rms = static_cast<double>(std::sqrt(power[i]));
            if (mel_grid_) mel_rms_[i] = rms;
            if (!files_.mel) continue;
            Row row;
            row.add(frame, start, center, i, filter.lower_hz, filter.center_hz, filter.upper_hz,
                    filter.bins, static_cast<double>(power[i]), rms, dbfs(rms));
            row.finish(files_.mel);
        }
        if (mel_grid_) mel_grid_->add(frame, mel_rms_);
    }
    if (mfcc_) {
        const auto& coefficients = mfcc_->analyze(power);
        if (files_.mfcc) {
            CoefficientRow row;
            row.add(frame, start, center);
            for (const auto value : coefficients) row.add(value);
            row.finish(files_.mfcc);
        }
        if (feature_archive_) feature_archive_->add(power, coefficients);
        if (deltas_) deltas_->add(coefficients);
    }
}

void CsvTables::write_bins(std::uint64_t frame, std::uint64_t start,
                           const std::vector<double>& amplitudes, const std::vector<PhaseBin>* phase,
                           const ReassignedFrame* reassigned) {
    if (flux_) {
        const auto flux = flux_->update(amplitudes);
        if (files_.flux) write_flux(files_.flux, frame, flux);
        if (onsets_ && flux) {
            if (const auto onset = onsets_->update(*flux)) write_onset(*onset);
        }
    }
    if (psd_) psd_->update(amplitudes);
    if (bands_) bands_->update(amplitudes);
    if (chroma_) write_chroma(frame, start, chroma_->analyze(amplitudes));
    if (mel_) write_mel(frame, start, mel_->analyze(amplitudes));
    if (!files_.bins) return;
    for (std::size_t k = region_.first_bin; k <= region_.last_bin; ++k) {
        Row row;
        measured(row, frame, start, fft_, window_, rate_, k, amplitudes[k]);
        if (phase) row.add((*phase)[k].phase_rad, (*phase)[k].instant_hz);
        coordinates(row, reassigned, k, start, rate_);
        row.finish(files_.bins);
    }
}

}  // namespace sweepglass
