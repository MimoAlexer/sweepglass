#pragma once

#include "options.hpp"
#include "events.hpp"
#include "detected_cues.hpp"
#include "onsets.hpp"
#include "onset_strip.hpp"
#include "bands.hpp"
#include "mel.hpp"
#include "chroma.hpp"
#include "triad_sequence.hpp"
#include "mfcc.hpp"
#include "mfcc_delta.hpp"
#include "spectral_archive.hpp"
#include "coherence.hpp"
#include "comparison.hpp"
#include "error_ranges.hpp"
#include "plot.hpp"
#include "delay.hpp"
#include "marks.hpp"
#include "envelope.hpp"
#include "output.hpp"
#include "overlay.hpp"
#include "pitch.hpp"
#include "note_detector.hpp"
#include "midi_writer.hpp"
#include "harmonics.hpp"
#include "phase.hpp"
#include "reassigned_frame.hpp"
#include "peak_filter.hpp"
#include "psd.hpp"
#include "refine.hpp"
#include "selection.hpp"
#include "spectrum.hpp"
#include "tracker.hpp"
#include "true_peak.hpp"

#include <cstdint>
#include <optional>

namespace sweepglass {

// Output owns the underlying streams. A null pointer disables a table.
struct CsvFiles {
    CsvFiles(OutputSet& outputs, const Options& opts);
    Output* noise;
    Output* cues;
    Output* peaks;
    Output* bins;
    Output* features;
    Output* tracks;
    Output* pitch;
    Output* notes;
    Output* note_labels;
    Output* midi;
    Output* harmonics;
    Output* stereo;
    Output* delay;
    Output* coherence;
    Output* comparison;
    Output* comparison_frames;
    Output* error_ranges;
    Output* error_labels;
    Output* flux;
    Output* onsets;
    Output* onset_labels;
    Output* events;
    Output* labels;
    Output* psd;
    Output* bands;
    Output* mel;
    Output* chroma;
    Output* triads;
    Output* chords;
    Output* chord_labels;
    Output* mfcc;
    Output* mfcc_deltas;
    Output* features_npz;
    Output* channels;
    Output* true_peaks;
    Output* envelope;
};

class CsvTables {
public:
    CsvTables(CsvFiles files, const Options& options, unsigned rate, const Selection& region,
              TrackOverlay* overlay);
    // The streaming delta sink addresses this table for its full lifetime.
    CsvTables(const CsvTables&) = delete;
    CsvTables& operator=(const CsvTables&) = delete;
    void write_noise(const std::vector<double>& raw_power, bool robust);
    void write_comparison(const Comparison& comparison);
    void write_error_range(const ErrorRange& range, std::uint64_t ref_start);
    std::uint64_t error_range_count() const { return error_range_count_; }
    void write_comparison_frame(std::uint64_t frame, std::uint64_t start, std::uint64_t ref_start,
                                const std::vector<double>& reference, const std::vector<double>& input,
                                std::size_t valid);
    std::size_t write_cues(const CueTable& cues);
    void write_envelope(const std::vector<EnvelopeBin>& columns);
    void write_channels(const WaveInfo& wave, const std::vector<ChannelMeter>& meters);
    void write_true_peaks(const WaveInfo& wave, const std::vector<TruePeakStats>& meters);
    void write_peaks(std::uint64_t frame, std::uint64_t start,
                     const std::vector<double>& amplitudes, const std::vector<Peak>& ranked,
                     const std::vector<PhaseBin>* phase, const PeakFilter* prominence,
                     const ReassignedFrame* reassigned);
    void write_metrics(std::uint64_t frame, std::uint64_t start, const std::vector<double>& samples,
                        std::size_t valid, const std::vector<double>& amplitudes);
    void update_coherence(const std::vector<std::complex<double>>& left,
                          const std::vector<std::complex<double>>& right);
    void write_pair(std::uint64_t frame, std::uint64_t start, const std::vector<double>& left,
                      const std::vector<double>& right, std::size_t valid);
    void write_harmonics(std::uint64_t frame, std::uint64_t start,
                         const std::vector<double>& samples, std::size_t valid);
    void write_pitch(std::uint64_t frame, std::uint64_t start,
                     const std::vector<double>& samples, std::size_t valid);
    void write_bins(std::uint64_t frame, std::uint64_t start, const std::vector<double>& amplitudes,
                    const std::vector<PhaseBin>* phase, const ReassignedFrame* reassigned);
    void finish();
    const Welch& spectrum() const { return psd_.value(); }
    const DetectedCues* mono_cues() const { return mono_cues_ ? &*mono_cues_ : nullptr; }
    const DetectedCues* aligned_cues() const { return aligned_cues_ ? &*aligned_cues_ : nullptr; }
    Annotations plot_annotations() const {
        return {plot_events_ ? &*plot_events_ : nullptr, plot_onsets_ ? &*plot_onsets_ : nullptr,
                plot_errors_ ? &*plot_errors_ : nullptr};
    }
    Annotations wave_annotations() const {
        return {wave_events_ ? &*wave_events_ : nullptr, wave_onsets_ ? &*wave_onsets_ : nullptr,
                wave_errors_ ? &*wave_errors_ : nullptr};
    }
    const MidiWriter& midi() const { return midi_.value(); }
    std::uint64_t chord_count() const { return chord_count_; }
    std::uint64_t note_count() const { return note_count_; }
    std::uint64_t onset_count() const { return onset_count_; }
    std::uint64_t event_count() const { return event_count_; }
    std::uint64_t track_count() const { return track_count_; }
    const Heatmap& chroma_image() const { return chroma_grid_.value(); }
    const Heatmap& mel_image() const { return mel_grid_.value(); }
    const std::vector<MelBand>& mel_filters() const { return mel_.value().filters(); }
    const OctaveBands& bands() const { return bands_.value(); }
    std::size_t band_count() const { return bands_ ? bands_->size() : 0; }
    std::uint64_t peak_count() const { return peak_count_; }
private:
    void capture(CueSource source, std::uint64_t id, std::uint64_t sample);
    void write_chroma(std::uint64_t frame, std::uint64_t start, const std::array<long double, 12>& power);
    void write_mel(std::uint64_t frame, std::uint64_t start, const std::vector<long double>& power);
    void write_event(const Event& event);
    void write_note(const Note& note);
    void write_chord(const TriadSpan& span);
    void write_flux(Output* out, std::uint64_t frame, const std::optional<Flux>& flux);
    void write_onset(const Onset& onset);
    CsvFiles files_;
    TrackOverlay* overlay_;
    bool refine_;
    unsigned fft_, window_, hop_, rate_;
    Selection region_;
    CueSource cue_source_;
    std::optional<DetectedCues> mono_cues_, aligned_cues_;
    std::optional<HannEstimator> estimator_;
    std::optional<Tracker> tracker_;
    std::optional<PitchDetector> pitch_;
    std::optional<NoteDetector> notes_;
    std::optional<MidiWriter> midi_;
    double a4_hz_ = 440;
    std::uint64_t note_count_ = 0, error_range_count_ = 0;
    std::optional<HarmonicMeter> harmonics_;
    double fundamental_hz_ = 0;
    unsigned harmonic_count_ = 0;
    std::optional<DelayMeter> delay_;
    std::optional<FluxMeter> flux_;
    std::optional<OnsetPicker> onsets_;
    std::optional<OnsetStrip> plot_onsets_, wave_onsets_;
    std::uint64_t onset_count_ = 0;
    std::optional<EventDetector> events_;
    std::optional<EventStrip> plot_events_, wave_events_;
    std::optional<ErrorStrip> plot_errors_, wave_errors_;
    std::optional<Welch> psd_;
    std::optional<OctaveBands> bands_;
    std::optional<MelBank> mel_;
    std::optional<Chroma> chroma_;
    double triad_db_ = -50;
    std::optional<TriadSequence> chords_;
    std::uint64_t chord_count_ = 0;
    std::optional<Heatmap> mel_grid_, chroma_grid_;
    std::vector<double> mel_rms_, chroma_rms_;
    std::optional<Mfcc> mfcc_;
    std::optional<MfccDelta> deltas_;
    std::optional<FeatureArchive> feature_archive_;
    std::optional<Coherence> coherence_;
    std::uint64_t peak_count_ = 0, track_count_ = 0, event_count_ = 0;
};

}  // namespace sweepglass
