#pragma once

#include "image.hpp"
#include "channel.hpp"

#include <filesystem>
#include <optional>
#include <cstdint>
#include <stdexcept>
#include <vector>

namespace sweepglass {

inline constexpr char version[] = "1.81.0";
struct UsageError : std::runtime_error { using std::runtime_error::runtime_error; };

enum class Action { analyze, help, find, show_version };
enum class CueSource { none, onsets, events, notes, errors, error_peaks };

inline const char* cue_source_name(CueSource source) {
    switch (source) {
    case CueSource::onsets: return "onsets";
    case CueSource::events: return "events";
    case CueSource::notes: return "notes";
    case CueSource::errors: return "errors";
    case CueSource::error_peaks: return "error-peaks";
    default: return "none";
    }
}

struct NoiseRange {
    std::uint64_t start, end;

    // Length is checked against the full window before these are needed.
    std::uint64_t frames(unsigned window, unsigned hop) const {
        return 1 + (end - start - window) / hop;
    }
    std::uint64_t tail(unsigned window, unsigned hop) const {
        return (end - start - window) % hop;
    }
};

struct PairSelection {
    Channel left, right;
    std::string label() const { return left.label() + "," + right.label(); }
};

struct Options {
    Action action = Action::analyze;
    std::string help_topic;
    std::filesystem::path input, png, plot, band_plot, waveform, envelope_csv, labels, audio, band_audio, aligned_audio;
    std::filesystem::path peak_csv, spectrum_csv, feature_csv, track_csv, pitch_csv, chroma_csv;
    std::filesystem::path chroma_png, chroma_plot, triad_csv;
    double triad_db = -50;
    std::filesystem::path chord_csv, chord_labels;
    unsigned chord_gap = 0, chord_min = 2;
    std::filesystem::path summary_file;
    bool measuring_summary() const { return summary || !summary_file.empty(); }
    std::filesystem::path loudness, loudness_history, loudness_plot;
    std::string loudness_mode = "signal";
    bool loudness_range = false;
    std::optional<double> target_lufs;
    double ceiling_dbtp = -1;
    std::filesystem::path normalized_audio;
    bool integrating_loudness() const {
        return !loudness.empty() || !loudness_plot.empty() || !normalized_audio.empty();
    }
    bool measuring_loudness() const { return integrating_loudness() || !loudness_history.empty(); }
    std::filesystem::path stereo_csv, coherence_csv, delay_csv, event_csv, psd_csv, bands_csv, channel_csv;
    std::filesystem::path true_peak_csv;
    unsigned fft = 2048, window = 0, hop = 0, top = 5, columns = 1152;
    bool automatic_length = false;
    std::optional<std::uint64_t> window_ns, hop_ns;
    bool rate_dependent_grid() const { return window_ns || hop_ns; }
    void resolve_grid(unsigned rate);
    Channel channel;
    std::optional<PairSelection> pair;
    std::string signal_label() const {
        if (channel.requires_pair() && pair) return channel.label() + " (" + pair->label() + ")";
        return channel.label();
    }
    bool needs_pair() const {
        return channel.requires_pair() || loudness_mode == "pair" || aligning() || !stereo_csv.empty() ||
               !delay_csv.empty() || !coherence_csv.empty();
    }
    std::filesystem::path harmonic_csv;
    std::optional<double> fundamental_hz;
    unsigned harmonic_count = 5;
    std::optional<double> pitch_low, pitch_high;
    double pitch_threshold = 0.8, a4_hz = 440;
    std::filesystem::path note_csv, note_labels, midi;
    unsigned midi_bpm = 120;
    unsigned note_gap = 0, note_min = 2;
    bool collecting_notes() const { return !note_csv.empty() || !note_labels.empty() || !midi.empty() || embed_cues == CueSource::notes; }
    bool drawing_chroma() const { return !chroma_png.empty() || !chroma_plot.empty(); }
    bool collecting_chords() const { return !chord_csv.empty() || !chord_labels.empty(); }
    bool measuring_triads() const { return !triad_csv.empty() || collecting_chords(); }
    bool measuring_chroma() const { return !chroma_csv.empty() || drawing_chroma() || measuring_triads(); }
    bool measuring_pitch() const { return !pitch_csv.empty() || collecting_notes(); }
    std::filesystem::path mel_csv, mfcc_csv, mfcc_deltas, features_npz, mel_png, mel_plot;
    unsigned mel_bands = 40, mfcc_count = 13, delta_radius = 2;
    double mfcc_floor_db = -100;
    bool drawing_mel() const { return !mel_png.empty() || !mel_plot.empty(); }
    unsigned feature_columns() const { return mel_bands + 3 * mfcc_count; }
    bool using_deltas() const { return !mfcc_deltas.empty() || !features_npz.empty(); }
    bool using_mfcc() const { return !mfcc_csv.empty() || using_deltas(); }
    bool using_mel() const { return !mel_csv.empty() || using_mfcc() || drawing_mel(); }
    bool plot_strips() const { return !plot.empty() || !mel_plot.empty() || !chroma_plot.empty(); }
    bool drawing_grid() const { return !png.empty() || !plot.empty() || drawing_mel() || drawing_chroma(); }
    unsigned max_lag = 0, bands_per_octave = 3;
    bool measuring_bands() const { return !bands_csv.empty() || !band_plot.empty(); }
    std::optional<int> lag_samples;
    bool invert_right = false;
    bool aligning() const { return !aligned_audio.empty() || lag_samples || invert_right; }
    int lag() const { return lag_samples.value_or(0); }
    unsigned trim() const { return static_cast<unsigned>(lag() < 0 ? -lag() : lag()); }
    bool mark_events = false;
    bool detecting_events() const { return mark_events || !event_csv.empty() || !labels.empty() || embed_cues == CueSource::events; }
    double band_gain_db = 0;
    std::optional<NoiseRange> noise_range;
    std::filesystem::path noise_csv, noise_file, residual_audio, float_audio;
    std::filesystem::path matrix, complex_matrix, npz;
    std::filesystem::path reference, comparison_csv, comparison_frames_csv;
    std::filesystem::path pair_audio, difference_audio, comparison_summary;
    std::filesystem::path error_ranges_csv, error_labels;
    std::optional<double> check_error, error_limit;
    unsigned error_gap = 0;
    bool mark_errors = false;
    double tolerance() const { return check_error.value_or(error_limit.value_or(0)); }
    bool locating_errors() const {
        return mark_errors || !error_ranges_csv.empty() || !error_labels.empty() ||
               embed_cues == CueSource::errors || embed_cues == CueSource::error_peaks;
    }
    bool measuring_error() const { return check_error || !comparison_summary.empty() || locating_errors(); }
    bool writing_comparison() const { return !pair_audio.empty() || !difference_audio.empty(); }
    bool comparing() const {
        return measuring_error() || writing_comparison() || !comparison_csv.empty() || !comparison_frames_csv.empty();
    }
    Channel reference_channel;
    std::optional<std::uint64_t> reference_start;
    Channel noise_channel;
    bool robust_noise = false;
    double reduction_db = 18, noise_factor = 1;
    bool reducing_noise() const { return noise_range && reduction_db > 0 && noise_factor > 0; }
    std::filesystem::path flux_csv, onset_csv, onset_labels;
    bool mark_onsets = false;
    double onset_db = -30;
    unsigned onset_radius = 2;
    bool detecting_onsets() const { return mark_onsets || !onset_csv.empty() || !onset_labels.empty() || embed_cues == CueSource::onsets; }
    bool measuring_flux() const { return !flux_csv.empty() || detecting_onsets(); }
    double event_db = -50;
    unsigned event_gap = 0, event_min = 1;
    double track_step = 4.0;
    unsigned track_gap = 2, overlay_tracks = 0;
    bool tracking() const { return overlay_tracks || !track_csv.empty(); }
    ImageSize limits{};
    std::filesystem::path cue_csv;
    std::optional<std::uint32_t> start_cue, end_cue;
    bool copy_cues = false, mark_cues = false;
    CueSource embed_cues = CueSource::none;
    bool reconstructing() const { return !band_audio.empty() || !residual_audio.empty(); }
    bool writing_selection() const {
        return !audio.empty() || !float_audio.empty() || !normalized_audio.empty() || reconstructing() || writing_comparison();
    }
    bool writing_audio() const { return writing_selection() || !aligned_audio.empty(); }
    bool reading_cues() const { return inspect || mark_cues || copy_cues || !cue_csv.empty() || start_cue || end_cue; }
    std::uint64_t start_ns = 0;
    std::optional<std::uint64_t> end_ns, start_sample, end_sample;
    double min_hz = 0, floor_db = -90, ceiling_db = 0;
    std::optional<double> display_floor_db;
    double display_floor() const { return display_floor_db.value_or(floor_db); }
    std::optional<double> max_hz, prominence_db;
    double peak_spacing_hz = 0;
    bool allow_float = false;
    bool phase = false, reassign = false, reassign_image = false, summary = false;
    bool force = false, quiet = false, refine = false, log_frequency = false, inspect = false;
    bool batch = false, fail_fast = false;
    std::filesystem::path batch_report;
    Options for_input(const std::filesystem::path& source) const;
    std::vector<std::filesystem::path> outputs() const;
};

Options parse_options(int argc, char** argv);

}  // namespace sweepglass
