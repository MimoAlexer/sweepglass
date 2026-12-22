#include "options.hpp"
#include "help.hpp"
#include "window.hpp"
#include "duration_grid.hpp"
#include "batch_paths.hpp"

#include <algorithm>
#include <cerrno>
#include <charconv>
#include <cmath>
#include <cstdlib>
#include <set>
#include <string>

namespace sweepglass {
namespace {

struct Destination {
    const char* flag;
    std::filesystem::path Options::*field;
};
// Parsing and no-clobber preflight use the same complete list of destinations.
constexpr Destination destinations[] = {
    {"--png", &Options::png}, {"--plot", &Options::plot}, {"--peaks", &Options::peak_csv},
    {"--tracks", &Options::track_csv}, {"--features", &Options::feature_csv},
    {"--summary-file", &Options::summary_file},
    {"--compare-summary", &Options::comparison_summary},
    {"--error-ranges", &Options::error_ranges_csv}, {"--error-labels", &Options::error_labels},
    {"--compare", &Options::comparison_csv}, {"--compare-frames", &Options::comparison_frames_csv},
    {"--loudness-plot", &Options::loudness_plot},
    {"--loudness", &Options::loudness}, {"--loudness-history", &Options::loudness_history},
    {"--noise-profile", &Options::noise_csv},
    {"--cues", &Options::cue_csv}, {"--midi", &Options::midi},
    {"--notes", &Options::note_csv}, {"--note-labels", &Options::note_labels},
    {"--harmonics", &Options::harmonic_csv}, {"--chroma", &Options::chroma_csv},
    {"--npz", &Options::npz},
    {"--matrix", &Options::matrix}, {"--complex-matrix", &Options::complex_matrix},
    {"--spectrum", &Options::spectrum_csv}, {"--pitch", &Options::pitch_csv},
    {"--flux", &Options::flux_csv}, {"--onsets", &Options::onset_csv}, {"--onset-labels", &Options::onset_labels},
    {"--stereo", &Options::stereo_csv}, {"--events", &Options::event_csv},
    {"--coherence", &Options::coherence_csv}, {"--delay", &Options::delay_csv},
    {"--bands", &Options::bands_csv}, {"--band-plot", &Options::band_plot},
    {"--psd", &Options::psd_csv}, {"--channel-stats", &Options::channel_csv},
    {"--chords", &Options::chord_csv}, {"--chord-labels", &Options::chord_labels},
    {"--triads", &Options::triad_csv},
    {"--chroma-png", &Options::chroma_png}, {"--chroma-plot", &Options::chroma_plot},
    {"--mel-png", &Options::mel_png}, {"--mel-plot", &Options::mel_plot},
    {"--mel", &Options::mel_csv}, {"--mfcc", &Options::mfcc_csv},
    {"--mfcc-deltas", &Options::mfcc_deltas}, {"--features-npz", &Options::features_npz},
    {"--true-peaks", &Options::true_peak_csv},
    {"--normalized-audio", &Options::normalized_audio},
    {"--float-audio", &Options::float_audio},
    {"--pair-audio", &Options::pair_audio}, {"--difference-audio", &Options::difference_audio},
    {"--aligned-audio", &Options::aligned_audio},
    {"--residual-audio", &Options::residual_audio},
    {"--audio", &Options::audio}, {"--band-audio", &Options::band_audio},
    {"--labels", &Options::labels}, {"--waveform", &Options::waveform}, {"--envelope", &Options::envelope_csv}
};

unsigned integer(const std::string& name, const std::string& value, unsigned low, unsigned high) {
    unsigned n = 0;
    const auto end = value.data() + value.size();
    const auto result = std::from_chars(value.data(), end, n);
    if (result.ec != std::errc{} || result.ptr != end || n < low || n > high) {
        throw UsageError(name + " requires an integer from " + std::to_string(low)
                         + " to " + std::to_string(high));
    }
    return n;
}

int parse_lag(const std::string& value) {
    const bool negative = value[0] == '-';
    const auto start = value.data() + (negative || value[0] == '+' ? 1 : 0);
    const auto end = value.data() + value.size();
    unsigned count = 0;
    const auto result = std::from_chars(start, end, count);
    if (result.ec != std::errc{} || result.ptr != end || count > 32768) {
        throw UsageError("--lag-samples requires an integer from -32768 to 32768");
    }
    return negative ? -static_cast<int>(count) : static_cast<int>(count);
}

Channel parse_channel(const std::string& value, const std::string& flag = "--channel") {
    if (value == "mix") return {};
    if (value == "mid") return {ChannelMode::mid};
    if (value == "side") return {ChannelMode::side};
    auto name = value;
    for (char& c : name) {
        if (c >= 'a' && c <= 'z') c = static_cast<char>(c - 'a' + 'A');
    }
    for (unsigned i = 0; i < speakers.size(); ++i) {
        if (name == speakers[i]) return {ChannelMode::speaker, i};
    }
    try {
        return {ChannelMode::number, integer(flag, value, 1, 65535)};
    } catch (const UsageError&) {
        throw UsageError(flag + " expects mix, mid, side, a channel number from 1 to 65535, or a speaker such as FL");
    }
}

PairSelection parse_pair(const std::string& value) {
    const auto separator = value.find(',');
    if (separator != std::string::npos) {
        try {
            auto left = parse_channel(value.substr(0, separator));
            auto right = parse_channel(value.substr(separator + 1));
            const auto stored = [](Channel c) {
                return c.mode == ChannelMode::number || c.mode == ChannelMode::speaker;
            };
            if (stored(left) && stored(right)) return {left, right};
        } catch (const UsageError&) {
            // Use the pair-specific diagnostic, including both valid formats.
        }
    }
    throw UsageError("--pair requires two stored channel numbers or speaker names, e.g. 2,1 or SL,SR");
}

std::uint64_t sample_index(const std::string& name, const std::string& value) {
    std::uint64_t n = 0;
    const auto end = value.data() + value.size();
    const auto result = std::from_chars(value.data(), end, n);
    if (result.ec != std::errc{} || result.ptr != end) {
        throw UsageError(name + " requires a nonnegative 64-bit sample index");
    }
    return n;
}

NoiseRange parse_noise_range(const std::string& value) {
    const auto split = value.find(':');
    if (split == std::string::npos) throw UsageError("--noise-range requires FIRST:END in samples");
    const NoiseRange range{sample_index("--noise-range", value.substr(0, split)),
                           sample_index("--noise-range", value.substr(split + 1))};
    if (range.end <= range.start) throw UsageError("--noise-range requires FIRST < END");
    return range;
}

std::uint64_t time_ns(const std::string& key, const std::string& value, bool milliseconds = false) {
    const std::size_t digits = milliseconds ? 6 : 9;
    // Use fixed-point seconds. ceil(0.07 * 44100) in binary floating point can
    // accidentally skip sample 3087, exactly on the requested boundary.
    const auto bad = [&]() {
        throw UsageError(key + (milliseconds
            ? " requires decimal milliseconds (up to 6 fractional digits)"
            : " requires nonnegative decimal seconds (up to 9 fractional digits)"));
    };
    const auto dot = value.find('.');
    const auto whole = value.substr(0, dot);
    const auto fraction = dot == std::string::npos ? "" : value.substr(dot + 1);
    if ((whole.empty() && fraction.empty()) || fraction.size() > digits) bad();
    std::uint64_t units = 0, ns = 0;
    for (const char c : whole) {
        if (c < '0' || c > '9') bad();
        units = units * 10 + static_cast<unsigned>(c - '0');
        if (units > 4294967296ULL) bad();
    }
    for (const char c : fraction) {
        if (c < '0' || c > '9') bad();
        ns = ns * 10 + static_cast<unsigned>(c - '0');
    }
    for (std::size_t i = fraction.size(); i < digits; ++i) ns *= 10;
    return units * (milliseconds ? 1000000ULL : 1000000000ULL) + ns;
}

double number(const std::string& key, const std::string& value) {
    char* end = nullptr;
    errno = 0;
    const double v = std::strtod(value.c_str(), &end);
    // A representable subnormal can set ERANGE. Reject true underflow
    // to zero and overflow, retaining every finite nonzero decimal.
    const bool invalid = errno != 0 && !(errno == ERANGE && v != 0 && std::isfinite(v));
    if (invalid || end != value.c_str() + value.size() || !std::isfinite(v)
        || value.find_first_not_of("0123456789+-.eE") != std::string::npos) {
        throw UsageError(key + " requires a finite decimal number");
    }
    return v;
}

}  // namespace

std::vector<std::filesystem::path> Options::outputs() const {
    std::vector<std::filesystem::path> paths;
    for (const auto& destination : destinations) {
        const auto& path = this->*(destination.field);
        if (!path.empty()) paths.push_back(path);
    }
    return paths;
}

Options Options::for_input(const std::filesystem::path& source) const {
    auto job = *this;
    job.input = source;
    job.batch = job.fail_fast = false;
    job.batch_report.clear();
    job.quiet = true;
    for (const auto& dest : destinations) {
        auto& path = job.*(dest.field);
        if (path.empty()) continue;
        try {
            path = batch_path(path, source);
        } catch (const std::invalid_argument& error) {
            throw UsageError(std::string(dest.flag) + " " + error.what());
        }
    }
    return job;
}

// Sample-based settings are checked immediately. A duration needs the input
// rate, so the same validation runs once the WAV header is available.
void Options::resolve_grid(unsigned rate) {
    if (window_ns) {
        const auto length = rounded_samples(*window_ns, rate, true);
        if (!length) throw UsageError("--window-ms must round to an even count from 16 through 65536");
        window = *length;
    }
    if (hop_ns) {
        const auto step = rounded_samples(*hop_ns, rate, false);
        if (!step) throw UsageError("--hop-ms must round to a count from 1 through 65536");
        hop = *step;
    }
    if (!window) window = fft;
    if (!supported_window(window)) throw UsageError("--window must be even from 16 through 65536");
    if (automatic_length) fft = automatic_fft(window);
    if (window > fft) throw UsageError("--window or --window-ms exceeds --fft. Increase --fft or use --fft auto.");
    if (max_lag > window / 2) throw UsageError("--max-lag cannot exceed half of --window (default --fft)");
    if (!max_lag) max_lag = std::min(64U, window / 2);
    if (!hop) hop = window / 4;
    if (hop > window) throw UsageError("--hop or --hop-ms cannot exceed --window (default --fft)");
    if (reconstructing() && hop > window / 2) {
        throw UsageError("--band-audio or --residual-audio requires --hop no larger than half of --window (default --fft)");
    }
}

Options parse_options(int argc, char** argv) {
    Options opts;
    std::set<std::string> seen;
    bool positional = false;
    for (int i = 1; i < argc; ++i) {
        const std::string key = argv[i];
        if (!positional && key == "--") {
            positional = true;
            continue;
        }
        if (positional || key.empty() || key.front() != '-') {
            if (key.empty() || !opts.input.empty()) throw UsageError("provide exactly one input WAV");
            opts.input = key;
            continue;
        }
        if (key == "--find") {
            if (i != 1 || argc != 3) throw UsageError("use sweepglass --find WORDS by itself");
            opts.action = Action::find;
            opts.help_topic = argv[2];
            return opts;
        }
        if (key == "--help" || key == "-h" || key == "--version") {
            opts.action = key == "--version" ? Action::show_version : Action::help;
            if (opts.action == Action::help && i == 1 && argc == 3) {
                opts.help_topic = argv[2];
                if (opts.help_topic.empty()) throw UsageError("empty help topic");
            }
            return opts;
        }
        if (!seen.insert(key).second) throw UsageError("duplicate option: " + key);
        if (key == "--allow-float") { opts.allow_float = true; continue; }
        if (key == "--loudness-range") { opts.loudness_range = true; continue; }
        if (key == "--force") { opts.force = true; continue; }
        if (key == "--log-frequency") { opts.log_frequency = true; continue; }
        if (key == "--mark-errors") { opts.mark_errors = true; continue; }
        if (key == "--mark-cues") { opts.mark_cues = true; continue; }
        if (key == "--copy-cues") { opts.copy_cues = true; continue; }
        if (key == "--invert-right") { opts.invert_right = true; continue; }
        if (key == "--reassign-image") { opts.reassign_image = true; continue; }
        if (key == "--reassign") { opts.reassign = true; continue; }
        if (key == "--phase") { opts.phase = true; continue; }
        if (key == "--refine") { opts.refine = true; continue; }
        if (key == "--summary") { opts.summary = true; continue; }
        if (key == "--inspect") { opts.inspect = true; continue; }
        if (key == "--mark-onsets") { opts.mark_onsets = true; continue; }
        if (key == "--mark-events") { opts.mark_events = true; continue; }
        if (key == "--fail-fast") { opts.fail_fast = true; continue; }
        if (key == "--quiet") { opts.quiet = true; continue; }
        const auto take = [&]() -> std::string {
            if (++i == argc || !*argv[i] || std::string(argv[i]).rfind("--", 0) == 0) {
                throw UsageError("missing value for " + key);
            }
            return argv[i];
        };
        if (key == "--batch-report") { opts.batch_report = take(); continue; }
        if (key == "--batch") {
            if (!opts.input.empty()) throw UsageError("choose an input WAV or --batch DIR");
            opts.input = take();
            opts.batch = true;
            continue;
        }
        bool output = false;
        for (const auto& dest : destinations) {
            if (key == dest.flag) {
                opts.*(dest.field) = take();
                output = true;
                break;
            }
        }
        if (output) continue;
        if (key == "--track-step") opts.track_step = number(key, take());
        else if (key == "--overlay-tracks") opts.overlay_tracks = integer(key, take(), 1, 6);
        else if (key == "--track-gap") opts.track_gap = integer(key, take(), 0, 12);
        else if (key == "--embed-cues") {
            const auto mode = take();
            for (const auto source : {CueSource::onsets, CueSource::events, CueSource::notes,
                                      CueSource::errors, CueSource::error_peaks}) {
                if (mode == cue_source_name(source)) opts.embed_cues = source;
            }
            if (opts.embed_cues == CueSource::none) {
                throw UsageError("--embed-cues requires onsets, events, notes, errors or error-peaks");
            }
        }
        else if (key == "--noise-estimator") {
            const auto mode = take();
            if (mode != "mean" && mode != "robust") {
                throw UsageError("--noise-estimator expects mean or robust");
            }
            opts.robust_noise = mode == "robust";
        }
        else if (key == "--delta-radius") opts.delta_radius = integer(key, take(), 1, 16);
        else if (key == "--mfcc-count") opts.mfcc_count = integer(key, take(), 1, 256);
        else if (key == "--mfcc-floor-db") opts.mfcc_floor_db = number(key, take());
        else if (key == "--mel-bands") opts.mel_bands = integer(key, take(), 1, 256);
        else if (key == "--target-lufs") opts.target_lufs = number(key, take());
        else if (key == "--ceiling-dbtp") opts.ceiling_dbtp = number(key, take());
        else if (key == "--loudness-mode") {
            opts.loudness_mode = take();
            if (opts.loudness_mode != "signal" && opts.loudness_mode != "program" && opts.loudness_mode != "pair") {
                throw UsageError("--loudness-mode requires signal, pair or program");
            }
        }
        else if (key == "--reference") opts.reference = take();
        else if (key == "--check-error") opts.check_error = number(key, take());
        else if (key == "--error-limit") opts.error_limit = number(key, take());
        else if (key == "--error-gap") opts.error_gap = integer(key, take(), 0, UINT32_MAX);
        else if (key == "--reference-channel") opts.reference_channel = parse_channel(take(), key);
        else if (key == "--reference-start") opts.reference_start = sample_index(key, take());
        else if (key == "--noise-file") opts.noise_file = take();
        else if (key == "--noise-channel") opts.noise_channel = parse_channel(take(), key);
        else if (key == "--noise-range") opts.noise_range = parse_noise_range(take());
        else if (key == "--noise-factor") opts.noise_factor = number(key, take());
        else if (key == "--reduction-db") opts.reduction_db = number(key, take());
        else if (key == "--band-gain-db") opts.band_gain_db = number(key, take());
        else if (key == "--onset-db") opts.onset_db = number(key, take());
        else if (key == "--onset-radius") opts.onset_radius = integer(key, take(), 0, 4096);
        else if (key == "--event-db") opts.event_db = number(key, take());
        else if (key == "--event-gap") opts.event_gap = integer(key, take(), 0, 65535);
        else if (key == "--event-min") opts.event_min = integer(key, take(), 1, UINT32_MAX);
        else if (key == "--lag-samples") opts.lag_samples = parse_lag(take());
        else if (key == "--bands-per-octave") {
            const auto d = integer(key, take(), 1, 24);
            if (d != 1 && d != 3 && d != 6 && d != 12 && d != 24) {
                throw UsageError("--bands-per-octave requires 1, 3, 6, 12 or 24");
            }
            opts.bands_per_octave = d;
        }
        else if (key == "--max-lag") opts.max_lag = integer(key, take(), 1, 32768);
        else if (key == "--fundamental-hz") opts.fundamental_hz = number(key, take());
        else if (key == "--harmonic-count") opts.harmonic_count = integer(key, take(), 2, 16);
        else if (key == "--midi-bpm") opts.midi_bpm = integer(key, take(), 20, 300);
        else if (key == "--chord-min") opts.chord_min = integer(key, take(), 1, UINT32_MAX);
        else if (key == "--chord-gap") opts.chord_gap = integer(key, take(), 0, 65535);
        else if (key == "--triad-db") opts.triad_db = number(key, take());
        else if (key == "--a4-hz") opts.a4_hz = number(key, take());
        else if (key == "--note-gap") opts.note_gap = integer(key, take(), 0, 65535);
        else if (key == "--note-min") opts.note_min = integer(key, take(), 1, UINT32_MAX);
        else if (key == "--pitch-low") opts.pitch_low = number(key, take());
        else if (key == "--pitch-high") opts.pitch_high = number(key, take());
        else if (key == "--pitch-threshold") opts.pitch_threshold = number(key, take());
        else if (key == "--columns") opts.columns = integer(key, take(), 1, 16384);
        else if (key == "--fft") {
            const auto value = take();
            if (value == "auto") opts.automatic_length = true;
            else opts.fft = integer(key, value, 16, 65536);
        }
        else if (key == "--window-ms") opts.window_ns = time_ns(key, take(), true);
        else if (key == "--hop-ms") opts.hop_ns = time_ns(key, take(), true);
        else if (key == "--window") opts.window = integer(key, take(), 16, 65536);
        else if (key == "--hop") opts.hop = integer(key, take(), 1, 65536);
        else if (key == "--top") opts.top = integer(key, take(), 1, 32769);
        else if (key == "--channel") opts.channel = parse_channel(take());
        else if (key == "--pair") opts.pair = parse_pair(take());
        else if (key == "--start-cue") opts.start_cue = integer(key, take(), 0, UINT32_MAX);
        else if (key == "--end-cue") opts.end_cue = integer(key, take(), 0, UINT32_MAX);
        else if (key == "--start-sample") opts.start_sample = sample_index(key, take());
        else if (key == "--end-sample") opts.end_sample = sample_index(key, take());
        else if (key == "--start-s") opts.start_ns = time_ns(key, take());
        else if (key == "--end-s") opts.end_ns = time_ns(key, take());
        else if (key == "--min-hz") opts.min_hz = number(key, take());
        else if (key == "--max-hz") opts.max_hz = number(key, take());
        else if (key == "--display-floor-db") opts.display_floor_db = number(key, take());
        else if (key == "--ceiling-db") opts.ceiling_db = number(key, take());
        else if (key == "--floor-db") opts.floor_db = number(key, take());
        else if (key == "--prominence-db") opts.prominence_db = number(key, take());
        else if (key == "--peak-spacing-hz") opts.peak_spacing_hz = number(key, take());
        else if (key == "--max-width") opts.limits.width = integer(key, take(), 1, 1048576);
        else if (key == "--max-height") opts.limits.height = integer(key, take(), 1, 32769);
        else throw UsageError("unknown option " + key + option_hint(key));
    }
    if (opts.input.empty()) throw UsageError("provide an input WAV");
    const bool exports = !opts.outputs().empty();
    if (!opts.batch_report.empty()) {
        if (!opts.batch) throw UsageError("--batch-report requires --batch");
        if (opts.batch_report.native().find_first_of("{}") != std::string::npos) {
            throw UsageError("--batch-report needs one fixed filename without braces");
        }
    }
    if (opts.fail_fast && !opts.batch) throw UsageError("--fail-fast requires --batch");
    if (opts.batch && (opts.summary || opts.inspect)) {
        if (exports || !opts.batch_report.empty()) {
            throw UsageError("batch --inspect and --summary print JSON only. For exports, use --summary-file '{name}.json'.");
        }
    } else if (opts.batch && !exports && !(opts.check_error && !opts.batch_report.empty())) {
        throw UsageError("--batch needs --inspect, --summary, output templates, or --check-error with --batch-report");
    }
    if (opts.summary && (opts.inspect || opts.quiet || (opts.force && !exports))) {
        throw UsageError("--summary cannot be combined with --inspect, --quiet or --force without exports");
    }
    if (opts.inspect && (exports || opts.quiet || opts.force)) {
        throw UsageError("--inspect is read-only and cannot be combined with exports, --quiet or --force");
    }
    if (opts.check_error && opts.error_limit) throw UsageError("choose --check-error or --error-limit");
    if (opts.tolerance() < 0 || opts.tolerance() > 2) {
        const auto name = opts.check_error ? "--check-error" : "--error-limit";
        throw UsageError(std::string(name) + " requires an absolute difference from 0 to 2");
    }
    if (opts.error_limit && !opts.measuring_error()) {
        throw UsageError("--error-limit requires --compare-summary, --error-ranges, --error-labels, --mark-errors or error cues");
    }
    if (seen.count("--error-gap") && !opts.locating_errors() && !(opts.inspect && !opts.reference.empty())) {
        throw UsageError("--error-gap requires error ranges, labels, marks, cues or --inspect with --reference");
    }
    if (opts.check_error && (opts.inspect || (opts.force && !exports && opts.batch_report.empty()))) {
        throw UsageError("--check-error cannot be combined with --inspect or --force without exports");
    }
    if (opts.target_lufs && (*opts.target_lufs < -70 || *opts.target_lufs > 0)) {
        throw UsageError("--target-lufs must be between -70 and 0");
    }
    if (opts.ceiling_dbtp < -30 || opts.ceiling_dbtp > 0) {
        throw UsageError("--ceiling-dbtp must be between -30 and 0");
    }
    if (seen.count("--ceiling-dbtp") && !opts.target_lufs) {
        throw UsageError("--ceiling-dbtp requires --target-lufs");
    }
    if (!opts.normalized_audio.empty() && !opts.target_lufs) {
        throw UsageError("--normalized-audio requires --target-lufs");
    }
    if (opts.target_lufs && opts.loudness.empty() && opts.normalized_audio.empty() && !opts.inspect) {
        throw UsageError("--target-lufs requires --loudness, --normalized-audio or --inspect");
    }
    if (opts.loudness_range && opts.loudness.empty() && !opts.inspect) {
        throw UsageError("--loudness-range requires --loudness or --inspect");
    }
    if (!opts.inspect && !opts.summary && !exports && !opts.check_error) {
        throw UsageError("choose --inspect, --summary, --check-error or an output file such as --peaks peaks.csv");
    }
    if (opts.reference.empty() &&
        (opts.comparing() || opts.reference_start || seen.count("--reference-channel"))) {
        throw UsageError("--compare, --compare-frames, --compare-summary, --check-error, --pair-audio, "
                         "--difference-audio, --error-ranges, --error-labels, --mark-errors, --reference-start, "
                         "--reference-channel and error cues require --reference");
    }
    if (!opts.reference.empty() && !opts.inspect && !opts.comparing()) {
        throw UsageError("--reference requires --compare, --compare-frames, --compare-summary, --check-error, "
                         "--pair-audio, --difference-audio, --error-ranges, --error-labels, --mark-errors, error cues or --inspect");
    }
    if (!seen.count("--mfcc-count")) opts.mfcc_count = std::min(opts.mfcc_count, opts.mel_bands);
    if (opts.mfcc_count > opts.mel_bands) throw UsageError("--mfcc-count cannot exceed --mel-bands");
    if (opts.mfcc_floor_db < -240 || opts.mfcc_floor_db > 0) {
        throw UsageError("--mfcc-floor-db must be between -240 and 0");
    }
    if ((seen.count("--mfcc-count") || seen.count("--mfcc-floor-db")) &&
        !opts.inspect && !opts.using_mfcc()) {
        throw UsageError("--mfcc-count and --mfcc-floor-db require --mfcc, --mfcc-deltas, --features-npz or --inspect");
    }
    if (seen.count("--delta-radius") && !opts.inspect && !opts.using_deltas()) {
        throw UsageError("--delta-radius requires --mfcc-deltas, --features-npz or --inspect");
    }
    if (seen.count("--mel-bands") && !opts.inspect && !opts.using_mel()) {
        throw UsageError("--mel-bands requires --mel, --mfcc, --mfcc-deltas, --features-npz, --mel-png, --mel-plot or --inspect");
    }
    if (seen.count("--bands-per-octave") && !opts.inspect && !opts.measuring_bands()) {
        throw UsageError("--bands-per-octave requires --bands, --band-plot or --inspect");
    }
    if (seen.count("--loudness-mode") && !opts.inspect && !opts.measuring_loudness()) {
        throw UsageError("--loudness-mode requires --loudness, --loudness-history, --loudness-plot, --normalized-audio or --inspect");
    }
    if (opts.pair && !opts.inspect && !opts.needs_pair()) {
        throw UsageError("--pair requires --inspect, --stereo, --delay, --coherence, --aligned-audio, --loudness-mode pair or --channel mid or side");
    }
    if (opts.embed_cues != CueSource::none) {
        if (opts.copy_cues) throw UsageError("choose --embed-cues or --copy-cues");
        if (!opts.inspect && !opts.writing_audio()) {
            throw UsageError("--embed-cues requires a WAV output (--audio, --float-audio, --normalized-audio, --band-audio, --residual-audio, --aligned-audio, --pair-audio, --difference-audio) or --inspect");
        }
    }
    if (opts.copy_cues && !opts.inspect && !opts.writing_audio()) {
        throw UsageError("--copy-cues requires a WAV output (--audio, --float-audio, --normalized-audio, --band-audio, --residual-audio, --aligned-audio, --pair-audio, --difference-audio) or --inspect");
    }
    if (!opts.inspect && opts.aligned_audio.empty() && opts.aligning()) {
        throw UsageError("--lag-samples and --invert-right require --aligned-audio or --inspect");
    }
    if (seen.count("--columns") && !opts.inspect && opts.waveform.empty() && opts.envelope_csv.empty() &&
        opts.loudness_plot.empty()) {
        throw UsageError("--columns requires --waveform, --envelope, --loudness-plot or --inspect");
    }
    if (opts.mark_errors && !opts.plot_strips() && opts.waveform.empty()) {
        throw UsageError("--mark-errors requires --waveform, --plot, --mel-plot or --chroma-plot");
    }
    if (opts.mark_cues && !opts.plot_strips() && opts.waveform.empty()) {
        throw UsageError("--mark-cues requires --waveform, --plot, --mel-plot or --chroma-plot");
    }
    if (opts.mark_events && !opts.plot_strips() && opts.waveform.empty()) {
        throw UsageError("--mark-events requires --waveform, --plot, --mel-plot or --chroma-plot");
    }
    if (opts.mark_onsets && !opts.plot_strips() && opts.waveform.empty()) {
        throw UsageError("--mark-onsets requires --waveform, --plot, --mel-plot or --chroma-plot");
    }
    if (!opts.inspect && !opts.detecting_onsets() && (seen.count("--onset-db") || seen.count("--onset-radius"))) {
        throw UsageError("--onset-db and --onset-radius require --onsets, --onset-labels, --mark-onsets, --embed-cues onsets or --inspect");
    }
    if (opts.onset_db < -240 || opts.onset_db > 0) {
        throw UsageError("--onset-db must be in [-240, 0]");
    }
    if (!opts.detecting_events() &&
        (seen.count("--event-db") || seen.count("--event-gap") || seen.count("--event-min"))) {
        throw UsageError("event options require --events, --labels, --mark-events or --embed-cues events");
    }
    if (opts.event_db < -240 || opts.event_db > 0) {
        throw UsageError("--event-db must be in [-240, 0]");
    }
    if (!opts.harmonic_csv.empty() && !opts.fundamental_hz) {
        throw UsageError("--harmonics requires --fundamental-hz");
    }
    if (!opts.inspect && opts.harmonic_csv.empty() && (opts.fundamental_hz || seen.count("--harmonic-count"))) {
        throw UsageError("--fundamental-hz and --harmonic-count require --harmonics or --inspect");
    }
    if (opts.midi.empty() && seen.count("--midi-bpm")) {
        throw UsageError("--midi-bpm requires --midi");
    }
    if (!opts.measuring_pitch() && (opts.pitch_low || opts.pitch_high ||
                                    seen.count("--pitch-threshold"))) {
        throw UsageError("pitch options require --pitch, --notes, --note-labels, --midi or --embed-cues notes");
    }
    if (!opts.inspect && !opts.collecting_chords() && (seen.count("--chord-gap") || seen.count("--chord-min"))) {
        throw UsageError("--chord-gap and --chord-min require --chords, --chord-labels or --inspect");
    }
    if (opts.triad_db < -240 || opts.triad_db > 0) {
        throw UsageError("--triad-db must be between -240 and 0");
    }
    if (seen.count("--triad-db") && !opts.measuring_triads() && !opts.inspect) {
        throw UsageError("--triad-db requires --triads, --chords, --chord-labels or --inspect");
    }
    if (seen.count("--a4-hz") && !opts.measuring_pitch() && !opts.measuring_chroma()) {
        throw UsageError("--a4-hz requires --triads, --chords, --chord-labels, --chroma, --chroma-png, --chroma-plot, --pitch, --notes, --note-labels, --midi or --embed-cues notes");
    }
    if (opts.a4_hz <= 0) throw UsageError("--a4-hz must be positive");
    if (!opts.inspect && !opts.collecting_notes() && (seen.count("--note-gap") || seen.count("--note-min"))) {
        throw UsageError("--note-gap and --note-min require --notes, --note-labels, --midi, --embed-cues notes or --inspect");
    }
    if (opts.pitch_threshold < 0 || opts.pitch_threshold > 1) {
        throw UsageError("--pitch-threshold must lie between 0 and 1");
    }
    if (opts.overlay_tracks && opts.plot.empty()) throw UsageError("--overlay-tracks requires --plot");
    if (!opts.tracking() && (seen.count("--track-step") || seen.count("--track-gap"))) {
        throw UsageError("--track-step and --track-gap require --tracks or --overlay-tracks");
    }
    if (opts.track_step < 0.01 || opts.track_step > 32768) {
        throw UsageError("--track-step must be between 0.01 and 32768 bins per hop");
    }
    if (opts.tracking() && opts.top > 32) {
        throw UsageError("--tracks and --overlay-tracks support at most 32 peaks per frame, reduce --top");
    }
    if (opts.peak_csv.empty() && !opts.tracking() && !opts.measuring_summary() &&
        (opts.prominence_db || seen.count("--peak-spacing-hz"))) {
        throw UsageError("--prominence-db and --peak-spacing-hz require --peaks, --tracks, --overlay-tracks, --summary-file or --summary");
    }
    if (opts.prominence_db && (*opts.prominence_db < 0 || *opts.prominence_db > 240)) {
        throw UsageError("--prominence-db must be between 0 and 240");
    }
    if (opts.peak_spacing_hz < 0) throw UsageError("--peak-spacing-hz cannot be negative");
    if (opts.reassign && opts.peak_csv.empty() && opts.spectrum_csv.empty()) {
        throw UsageError("--reassign requires --peaks or --spectrum");
    }
    if (opts.phase && opts.peak_csv.empty() && opts.spectrum_csv.empty()) {
        throw UsageError("--phase requires --peaks or --spectrum");
    }
    if (opts.refine && opts.peak_csv.empty()) throw UsageError("--refine requires --peaks");
    if (!opts.inspect && opts.reassign_image && opts.png.empty() && opts.plot.empty()) {
        throw UsageError("--reassign-image requires --png, --plot or --inspect");
    }
    if (!opts.inspect && opts.log_frequency && opts.png.empty() && opts.plot.empty()) {
        throw UsageError("--log-frequency requires --png or --plot");
    }
    if (opts.drawing_chroma() && opts.limits.height && opts.limits.height < 12) {
        throw UsageError("--chroma-png and --chroma-plot need all 12 classes. Increase --max-height to 12 or more.");
    }
    if (!opts.inspect && !opts.drawing_grid() && (opts.limits.width || opts.limits.height)) {
        throw UsageError("--max-width and --max-height require --png, --plot, --mel-png, --mel-plot, --chroma-png or --chroma-plot");
    }
    if (!supported_length(opts.fft)) throw UsageError("--fft must be a power of two");
    if (opts.window_ns && opts.window) throw UsageError("choose either --window or --window-ms");
    if (opts.hop_ns && opts.hop) throw UsageError("choose either --hop or --hop-ms");
    if (opts.automatic_length && !opts.window && !opts.window_ns) {
        throw UsageError("--fft auto requires --window or --window-ms");
    }
    if (opts.floor_db < -240 || opts.floor_db >= 0) {
        throw UsageError("--floor-db must be in [-240, 0)");
    }
    if (!opts.inspect && !opts.drawing_grid() && opts.band_plot.empty() &&
        (opts.display_floor_db || seen.count("--ceiling-db"))) {
        throw UsageError("--display-floor-db and --ceiling-db require --png, --plot, --band-plot, --mel-png, --mel-plot, --chroma-png, --chroma-plot or --inspect");
    }
    if (opts.display_floor() < -240 || opts.ceiling_db > 0 || opts.display_floor() >= opts.ceiling_db) {
        throw UsageError("require -240 <= --display-floor-db (defaults to --floor-db) < --ceiling-db <= 0");
    }
    if (opts.ceiling_db == 0) opts.ceiling_db = 0;  // Canonicalize a user-supplied negative zero.
    if ((opts.start_cue || opts.end_cue) &&
        (opts.start_sample || opts.end_sample || seen.count("--start-s") || opts.end_ns)) {
        throw UsageError("choose cue IDs, sample indices or seconds for the entire selection");
    }
    if ((opts.start_sample || opts.end_sample) && (seen.count("--start-s") || opts.end_ns)) {
        throw UsageError("choose either seconds or sample indices for the entire selection");
    }
    if (opts.end_sample && *opts.end_sample <= opts.start_sample.value_or(0)) {
        throw UsageError("--end-sample must be greater than --start-sample");
    }
    if (opts.end_ns && *opts.end_ns <= opts.start_ns) {
        throw UsageError("--end-s must be greater than --start-s");
    }
    if (opts.min_hz < 0 || (opts.max_hz && *opts.max_hz < opts.min_hz)) {
        throw UsageError("require 0 <= --min-hz <= --max-hz");
    }
    if (opts.max_lag && opts.delay_csv.empty() && opts.comparison_frames_csv.empty()) {
        throw UsageError("--max-lag requires --delay or --compare-frames");
    }
    if (!opts.rate_dependent_grid()) opts.resolve_grid(0);
    const bool reference = opts.noise_range || !opts.noise_file.empty();
    if (seen.count("--noise-estimator") && !reference) {
        throw UsageError("--noise-estimator requires --noise-range or --noise-file");
    }
    if (seen.count("--noise-channel") && opts.noise_file.empty()) {
        throw UsageError("--noise-channel requires --noise-file");
    }
    if (reference && !opts.inspect && opts.noise_csv.empty() && !opts.reconstructing()) {
        throw UsageError("--noise-file and --noise-range require --noise-profile, --band-audio, --residual-audio or --inspect");
    }
    if (!reference && !opts.noise_csv.empty()) {
        throw UsageError("--noise-profile requires --noise-range FIRST:END or --noise-file");
    }
    if ((seen.count("--noise-factor") || seen.count("--reduction-db")) &&
        (!reference || (!opts.inspect && !opts.reconstructing()))) {
        throw UsageError("--noise-factor and --reduction-db require --noise-range or --noise-file plus --band-audio, --residual-audio or --inspect");
    }
    if (opts.reduction_db < 0 || opts.reduction_db > 120) {
        throw UsageError("--reduction-db must be in [0, 120]");
    }
    if (opts.noise_factor < 0 || opts.noise_factor > 100) {
        throw UsageError("--noise-factor must be in [0, 100]");
    }
    if (!opts.reconstructing() && seen.count("--band-gain-db")) {
        throw UsageError("--band-gain-db requires --band-audio or --residual-audio");
    }
    if (opts.band_gain_db < -120 || opts.band_gain_db > 0) {
        throw UsageError("--band-gain-db must be in [-120, 0]");
    }
    return opts;
}

}  // namespace sweepglass
