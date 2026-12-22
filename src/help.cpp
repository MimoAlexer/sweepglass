#include "help.hpp"
#include "options.hpp"

#include <algorithm>
#include <array>
#include <iomanip>
#include <iostream>
#include <sstream>
#include <string_view>
#include <vector>

namespace sweepglass {
namespace {

using View = std::string_view;

struct Topic {
    View name, title, guidance, example;
};
struct Flag {
    View topic, syntax, description;
    View name() const { return syntax.substr(0, syntax.find_first_of(" ,")); }
};

// The short and full help and typo diagnostics share the same option names.
constexpr Topic topics[] = {
    {"input", "Choose samples and a transform",
     "Use seconds, sample indices or cue IDs for both boundaries. The end sample\n"
     "is excluded. The cue table retains both endpoints. Use a shorter window for\n"
     "rapid changes, and a larger FFT for a finer frequency grid. Inspect first to\n"
     "check the sample range, amount of padding and output sizes without decoding.",
     "./sweepglass examples/calls.wav --fft 1024 --hop 80 --inspect"},
    {"display", "Draw a spectrogram, waveform or band chart",
     "In spectrograms, time runs to the right and frequency increases upward. The\n"
     "image limits keep the strongest value per pixel. CSV tables retain the full\n"
     "measurement grid. To brighten quiet audio without changing peak selection,\n"
     "set --display-floor-db and --ceiling-db. Band charts use these limits too.",
     "./sweepglass examples/calls.wav --plot sg-plot.svg --waveform sg-wave.svg"},
    {"tones", "Find peaks, tracks, pitch and harmonic distortion",
     "Choose peaks for a list of tones, tracks for trajectories and pitch for a\n"
     "single note. Phase follows the same bin across adjacent frames. Refinement\n"
     "uses an isolated peak in one frame. For tracking, set --top to at most 32.\n"
     "Group a single melody into note intervals with --notes and --note-labels.\n"
     "For a known test tone, use --fundamental-hz F --harmonics levels.csv.",
     "./sweepglass examples/fractional.wav --fft 256 --peaks sg-tones.csv --phase --refine"},
    {"levels", "Measure levels and spectral energy",
     "Channel statistics include every selected sample. Frame features and power\n"
     "summaries use the chosen window and hop. The band table groups complete bins\n"
     "by center frequency around 1 kHz. DC has its own row when selected.",
     "./sweepglass examples/calls.wav --psd sg-psd.csv --bands sg-bands.csv"},
    {"compare", "Compare two recordings",
     "Use the same sample rate in both files. The reference defaults to the input\n"
     "start index. For a trimmed copy, set --reference-start explicitly. The JSON\n"
     "report and WAVs cover all selected samples. The frame and frequency tables\n"
     "use the analysis grid. With --check-error, valid outputs survive exit 3.",
     "./sweepglass examples/reduced.wav --reference examples/noisy-take.wav --compare-summary sg-change.json"},
    {"stereo", "Compare two channels",
     "Choose two channel numbers or speakers, such as 3,1 or SL,SR. Positive lag\n"
     "means R is late. A negative score means the matched signal is inverted.\n"
     "Check competing matches before passing a delay to the aligned audio export.",
     "./sweepglass examples/alignment.wav --fft 512 --hop 512 --delay sg-delay.csv"},
    {"events", "Locate activity in a frequency range",
     "The event threshold applies to the sum of selected bin powers. Adjust the\n"
     "frequency range first. The gap and minimum count frames. Labels and markers\n"
     "use the original timeline and share event IDs with the CSV. For attacks or\n"
     "tone changes use --flux and pick the strongest rises with --onsets.",
     "./sweepglass examples/calls.wav --min-hz 3000 --events sg-events.csv"},
    {"audio", "Save PCM32 or IEEE float copies",
     "All WAV outputs retain the input sample rate. Only the reconstructed band\n"
     "uses frequency limits. For alignment use the lag as measured, including its\n"
     "sign. The copy keeps the overlapping samples and leaves all reports unchanged.",
     "./sweepglass examples/calls.wav --end-s 1 --max-hz 1500 --band-audio sg-low.wav"},
    {"files", "Manage files and diagnostics",
     "Output directories must exist. Existing files are protected by default.\n"
     "Use ./ before an output name starting with a dash. Place -- before an input\n"
     "name that begins with a dash. Exit codes are 0 for success, 2 for invalid\n"
     "usage and 1 for file or processing errors. A completed --check-error run\n"
     "returns 3 when the reference tolerance is exceeded.",
     "./sweepglass examples/notes.wav --quiet --pitch sg-pitch.csv"},
};

constexpr Flag flags[] = {
    {"input", "summary-file FILE", "Save the same measurement JSON with the exports"},
    {"input", "summary", "Print measured levels and spectral peaks as JSON"},
    {"input", "allow-float", "Read IEEE float WAV at 32 or 64 bits in [-1, 1]"},
    {"input", "inspect", "Plan frames, bins and output sizes as JSON. No files."},
    {"input", "channel MODE", "mix, mid, side, a channel from 1 or a speaker name"},
    {"input", "start-s SEC", "First sample at or after the given time [0]"},
    {"input", "end-s SEC", "Stop before this time [end of recording]"},
    {"input", "start-sample N", "First included sample index instead of seconds"},
    {"input", "end-sample N", "First excluded sample index instead of seconds"},
    {"input", "cues FILE", "WAV cue CSV including both selection endpoints"},
    {"input", "start-cue ID", "Start at the sample offset of a WAV cue point"},
    {"input", "end-cue ID", "Stop before the sample offset of a WAV cue point"},
    {"input", "fft N", "Power of two 16..65536 [2048], or auto for window"},
    {"input", "window-ms MS", "Window duration, nearest even sample count"},
    {"input", "hop-ms MS", "Hop duration, nearest whole sample count"},
    {"input", "window M", "Periodic Hann length, even from 16 through N [N]"},
    {"input", "hop H", "Step of 1 to M samples between windows [M/4]"},
    {"input", "min-hz HZ", "Lowest included bin center [0]"},
    {"input", "max-hz HZ", "Highest included bin center [Nyquist]"},
    {"display", "png FILE", "RGB spectrogram with high frequencies at the top"},
    {"display", "chroma-png FILE", "Pitch-class RMS by time, C at bottom, B at top"},
    {"display", "chroma-plot FILE", "Chromagram with pitch names, tuning and levels"},
    {"display", "mel-png FILE", "Mel spectrogram of band RMS, lowest band at bottom"},
    {"display", "mel-plot FILE", "SVG with Mel filter centers and RMS level scale"},
    {"display", "plot FILE", "Self-contained SVG spectrogram with axes and scale"},
    {"display", "display-floor-db DB", "Display minimum in dBFS [same as --floor-db]"},
    {"display", "ceiling-db DB", "Display maximum in dBFS, above the minimum [0]"},
    {"display", "reassign-image", "Move energy to estimated times and frequencies"},
    {"display", "log-frequency", "Space positive frequency bins on a logarithmic axis"},
    {"display", "max-width N", "Cap spectrogram columns at 1 to 1048576"},
    {"display", "max-height N", "Cap spectrogram rows at 1 to 32769"},
    {"display", "mark-cues", "Show WAV cue IDs below spectrograms or waveforms"},
    {"display", "band-plot FILE", "SVG of average and strongest frame power per band"},
    {"display", "waveform FILE", "SVG of signed extrema, mean and RMS"},
    {"display", "envelope FILE", "CSV of waveform ranges, locations, mean and RMS"},
    {"display", "columns N", "Waveform, envelope or loudness, 1 to 16384 [1152]"},
    {"tones", "reassign", "Estimate local time and Hz in peaks or spectrum CSV"},
    {"tones", "peaks FILE", "Ranked spectral peaks by frame"},
    {"tones", "top N", "Peaks per frame, 1 to 32769 [5]"},
    {"tones", "floor-db DB", "Peak threshold and default display floor [-90 dBFS]"},
    {"tones", "prominence-db DB", "Minimum local peak prominence, 0 to 240 dB"},
    {"tones", "peak-spacing-hz HZ", "Minimum bin-center separation, 0 to Nyquist [0]"},
    {"tones", "refine", "Estimate isolated tones between bins in --peaks"},
    {"tones", "phase", "Append radians and frequency to --peaks or --spectrum"},
    {"tones", "tracks FILE", "CSV linking peaks across frames by track ID"},
    {"tones", "track-step BINS", "Allowed motion per hop, 0.01 to 32768 bins [4]"},
    {"tones", "track-gap N", "Bridge 0 to 12 missed frames [2]"},
    {"tones", "overlay-tracks N", "Show 1 to 6 prominent tracks in --plot"},
    {"tones", "harmonics FILE", "Fit harmonic levels, distortion and residual RMS"},
    {"tones", "fundamental-hz F", "Known tone in Hz, at least two cycles per window"},
    {"tones", "harmonic-count H", "Number of orders including the first, 2 to 16 [5]"},
    {"tones", "chords FILE", "Timed spans of matching major and minor triads"},
    {"tones", "chord-labels FILE", "Tab-separated chord intervals for an editor"},
    {"tones", "chord-gap N", "Bridge 0 to 65535 rejected frames per gap [0]"},
    {"tones", "chord-min N", "Minimum detected frames in a chord [2]"},
    {"tones", "triads FILE", "Major/minor triad evidence and labels by frame"},
    {"tones", "triad-db DB", "Minimum pitch-class power, -240 to 0 dBFS [-50]"},
    {"tones", "chroma FILE", "Power by pitch class, C through B, per frame"},
    {"tones", "pitch FILE", "Pitch, clarity, nearest note and cents by frame"},
    {"tones", "notes FILE", "CSV of stable notes, timing and tuning"},
    {"tones", "midi FILE", "One-track MIDI file of the selected melody"},
    {"tones", "midi-bpm BPM", "Beat grid for --midi, integer 20 to 300 [120]"},
    {"tones", "note-labels FILE", "Tab-separated note intervals for an audio editor"},
    {"tones", "a4-hz HZ", "Positive A4 tuning reference in Hz [440]"},
    {"tones", "note-gap N", "Bridge 0 to 65535 unvoiced frames per gap [0]"},
    {"tones", "note-min N", "Minimum voiced frames per note [2]"},
    {"tones", "pitch-low HZ", "Lowest accepted pitch [2 * rate / window]"},
    {"tones", "pitch-high HZ", "Highest accepted pitch [rate / 4]"},
    {"tones", "pitch-threshold X", "Minimum pitch clarity from 0 to 1 [0.8]"},
    {"levels", "true-peaks FILE", "Stored channels on a 4x grid, peak times and dBTP"},
    {"levels", "channel-stats FILE", "RMS, offset, crest factor and rail counts per channel"},
    {"levels", "features FILE", "Levels and spectral descriptors per frame"},
    {"compare", "reference FILE", "Aligned second WAV at the input sample rate"},
    {"compare", "reference-start N", "First reference sample [input start index]"},
    {"compare", "reference-channel CH", "Signal in the reference recording [mix]"},
    {"compare", "compare-summary FILE", "Whole-selection error statistics as JSON"},
    {"compare", "mark-errors", "Show difference ranges below a plot or waveform"},
    {"compare", "error-ranges FILE", "CSV of sample ranges exceeding the tolerance"},
    {"compare", "error-labels FILE", "Error intervals as editor labels"},
    {"compare", "error-limit X", "Report differences over X without exit 3 [0]"},
    {"compare", "error-gap N", "Merge across at most N good samples [0]"},
    {"compare", "check-error X", "Exit 3 if any absolute difference exceeds X [0..2]"},
    {"compare", "compare-frames FILE", "Level, difference and lag against a reference"},
    {"compare", "compare FILE", "Gain, residual PSD, coherence and phase by bin"},
    {"levels", "features-npz FILE", "Compressed Mel powers, MFCCs and both differences"},
    {"levels", "npz FILE", "Compressed complex spectrum, axes and settings"},
    {"levels", "matrix FILE", "Frame by bin array of linear amplitudes (NPY f8)"},
    {"levels", "complex-matrix FILE", "Normalized complex coefficients (NPY c16)"},
    {"levels", "spectrum FILE", "Every selected bin per frame, including silence"},
    {"levels", "loudness-mode MODE", "K-weight signal, pair or program [signal]"},
    {"levels", "loudness FILE", "Gated loudness and maximum levels as JSON"},
    {"levels", "target-lufs X", "Plan a constant gain for -70 to 0 LUFS"},
    {"levels", "ceiling-dbtp DB", "Limit planned gain by 4x peak, -30 to 0 [-1]"},
    {"levels", "loudness-range", "Add gated 10th to 95th percentile range to JSON"},
    {"levels", "loudness-plot FILE", "SVG of timed levels, integrated level and gate"},
    {"levels", "loudness-history FILE", "400 ms and 3 s levels in LUFS every tenth"},
    {"levels", "psd FILE", "Welch power density and maximum amplitude per bin"},
    {"levels", "mel FILE", "Triangular Mel filter power per frame"},
    {"levels", "mfcc FILE", "Mel-frequency cepstral coefficients per frame"},
    {"levels", "mfcc-deltas FILE", "MFCC differences and accelerations per frame"},
    {"levels", "delta-radius N", "Regression radius in frames, 1 through 16 [2]"},
    {"levels", "mfcc-count N", "Coefficients including c0 [up to 13 by default]"},
    {"levels", "mfcc-floor-db DB", "Floor before log power, -240 through 0 [-100]"},
    {"levels", "mel-bands N", "Mel filter count, 1 to 256 [40]"},
    {"levels", "bands FILE", "Mean power, RMS and strongest frame per octave band"},
    {"levels", "bands-per-octave D", "Divisions per octave, 1, 3, 6, 12 or 24 [3]"},
    {"stereo", "pair LEFT,RIGHT", "Ordered pair for stereo or mid/side [1,2 on stereo]"},
    {"stereo", "stereo FILE", "L/R and mid/side levels and correlation per frame"},
    {"stereo", "coherence FILE", "Power densities, phase and coherence per bin"},
    {"stereo", "delay FILE", "Lag of R, signed correlation and runner-up by frame"},
    {"stereo", "max-lag N", "Search radius, 1 to window/2 [min(64, window/2)]"},
    {"events", "events FILE", "CSV of intervals above a band-power threshold"},
    {"events", "labels FILE", "Tab-separated start time, end time and label"},
    {"events", "mark-events", "Mark events on --waveform or --plot"},
    {"events", "flux FILE", "CSV of rising and falling spectral change"},
    {"events", "onsets FILE", "CSV of local maxima in rising spectral flux"},
    {"events", "onset-labels FILE", "Tab-separated point labels for an audio editor"},
    {"events", "mark-onsets", "Mark attacks on --waveform or --plot"},
    {"events", "onset-db DB", "Inclusive rise threshold, -240 to 0 dBFS [-30]"},
    {"events", "onset-radius K", "Look K frames each way, 0 to 4096 [2]"},
    {"events", "event-db DB", "Inclusive band power, -240 to 0 dBFS [-50]"},
    {"events", "event-gap N", "Join across 0 to 65535 quiet frames [0]"},
    {"events", "event-min N", "Minimum number of active frames per event [1]"},
    {"audio", "audio FILE", "Unfiltered mono PCM32 WAV of the selected signal"},
    {"audio", "normalized-audio FILE", "Apply --target-lufs to a binary64 WAV copy"},
    {"audio", "float-audio FILE", "Selected signal as a mono IEEE binary64 WAV"},
    {"compare", "pair-audio FILE", "Stereo float64 WAV, reference L and input R"},
    {"compare", "difference-audio FILE", "Mono float64 WAV, (input - reference) / 2"},
    {"audio", "embed-cues MODE", "WAV cues at onsets, events, notes, errors or error-peaks"},
    {"audio", "copy-cues", "Keep WAV markers relative to each exported clip"},
    {"audio", "band-audio FILE", "Mono WAV from selected bins. Use hop <= window/2."},
    {"audio", "residual-audio FILE", "Original minus filtered WAV, in PCM32 codes"},
    {"audio", "noise-file FILE", "Separate noise WAV, same rate as the input"},
    {"audio", "noise-channel CH", "Reference channel, independent of input [mix]"},
    {"audio", "noise-range A:B", "Learn from samples [A,B) of the reference WAV"},
    {"audio", "noise-profile FILE", "Reference power per selected FFT bin"},
    {"audio", "noise-estimator MODE", "Average power or robust block median [mean]"},
    {"audio", "reduction-db DB", "Limit noise attenuation to 0 through 120 dB [18]"},
    {"audio", "noise-factor X", "Subtract X times the noise power, 0 to 100 [1]"},
    {"audio", "band-gain-db DB", "Band reconstruction gain from -120 to 0 dB [0]"},
    {"audio", "aligned-audio FILE", "Stereo WAV of overlapping channel pairs"},
    {"audio", "lag-samples N", "Compensate R lag, -32768 to 32768 samples [0]"},
    {"audio", "invert-right", "Reverse R polarity only in --aligned-audio"},
    {"files", "force", "Replace existing regular output files"},
    {"files", "batch DIR", "Use --inspect, --summary or {name}/{stem} output templates"},
    {"files", "batch-report FILE", "Save one JSON status report for the batch"},
    {"files", "fail-fast", "Stop a batch after the first nonzero status"},
    {"files", "quiet", "Suppress the completion summary"},
    {"files", "help, -h [TOPIC]", "Show every option or one topic with an example"},
    {"files", "find WORDS", "Search option names and descriptions offline"},
    {"files", "version", "Print the version"},
};

View resolve_topic(View key) {
    if (key.empty() || key == "all") return {};
    if (key == "-h") return "files";
    if (key.substr(0, 2) == "--") key.remove_prefix(2);
    else {
        for (const auto& topic : topics) if (topic.name == key) return topic.name;
    }
    for (const auto& flag : flags) if (flag.name() == key) return flag.topic;
    std::string message = "unknown help topic. Choose";
    for (const auto& topic : topics) message += " " + std::string(topic.name);
    throw UsageError(message + " or an option name");
}

// Unit-cost insertions, deletions, substitutions and adjacent swaps. A fixed
// three-row table bounds the work even for an arbitrarily long argument.
unsigned distance(View a, View b) {
    constexpr unsigned cap = 40;
    if (a.size() >= cap || b.size() >= cap) return cap;
    std::array<std::array<unsigned, cap>, 3> grid{};
    for (unsigned j = 0; j <= b.size(); ++j) grid[0][j] = j;
    for (unsigned i = 1; i <= a.size(); ++i) {
        auto& row = grid[i % 3];
        const auto& prev = grid[(i + 2) % 3];
        row[0] = i;
        for (unsigned j = 1; j <= b.size(); ++j) {
            const unsigned penalty = a[i - 1] == b[j - 1] ? 0 : 1;
            row[j] = std::min({prev[j] + 1, row[j - 1] + 1, prev[j - 1] + penalty});
            if (i > 1 && j > 1 && a[i - 1] == b[j - 2] && a[i - 2] == b[j - 1]) {
                row[j] = std::min(row[j], grid[(i + 1) % 3][j - 2] + 1);
            }
        }
    }
    return grid[a.size() % 3][b.size()];
}

// Share the exact declarations used by --help. Avoid locale-dependent
// classification so a punctuation-heavy query like --pitch-low works
// consistently on any machine.
std::string searchable(View text) {
    std::string result(text);
    for (auto& c : result) {
        if (c >= 'A' && c <= 'Z') c = static_cast<char>(c - 'A' + 'a');
        else if (!(c >= 'a' && c <= 'z') && !(c >= '0' && c <= '9')) c = ' ';
    }
    return result;
}

void print_flag(const Flag& flag) {
    std::cout << "  --" << std::left << std::setw(22) << flag.syntax << flag.description << '\n';
}

void print_heading(const Topic& topic) {
    std::cout << '\n' << topic.title << "  (--help " << topic.name << ")\n";
}

}  // namespace

void find_options(std::string_view query) {
    if (query.size() > 256) throw UsageError("--find accepts up to 256 bytes");
    std::istringstream words(searchable(query));
    std::vector<std::string> terms;
    for (std::string word; words >> word;) terms.push_back(word);
    if (terms.empty()) throw UsageError("--find requires at least one ASCII letter or digit");
    bool any = false;
    for (const auto& topic : topics) {
        bool heading = false;
        for (const auto& flag : flags) {
            if (flag.topic != topic.name) continue;
            const auto text = searchable(flag.syntax) + ' ' + searchable(flag.description);
            if (!std::all_of(terms.begin(), terms.end(), [&](const std::string& term) {
                    return text.find(term) != std::string::npos;
                })) continue;
            if (!heading) print_heading(topic);
            print_flag(flag);
            heading = any = true;
        }
    }
    if (!any) std::cout << "No matching options. Try fewer words or use --help.\n";
}

std::string option_hint(View key) {
    if (key.substr(0, 2) != "--" || key.size() < 5 || key.size() > 40) return {};
    key.remove_prefix(2);
    unsigned best = key.size() > 5 ? 3 : 2;
    View result;
    for (const auto& flag : flags) {
        const auto score = distance(key, flag.name());
        if (score < best) {
            best = score;
            result = flag.name();
        } else if (score == best) {
            result = {};  // A tie does not justify a suggestion.
        }
    }
    return result.empty() ? "" : ". Closest option is --" + std::string(result);
}

void print_help(View key) {
    const auto selected = resolve_topic(key);
    std::cout << "Sweepglass " << version << " | Offline WAV spectrograms and audio measurements\n"
              << "Usage: sweepglass INPUT.wav [options] OUTPUTS\n"
              << "       sweepglass --batch DIR [options] OUTPUT-TEMPLATES\n"
              << "       sweepglass --help [topic or option]\n";
    if (selected.empty()) {
        std::cout << "\nChoose outputs, --summary for measurements or --inspect for a plan.\n"
                  << "Try --find pitch to search, or --help compare for a worked example.\n";
    }
    View example = topics[0].example;
    for (const auto& topic : topics) {
        if (!selected.empty() && topic.name != selected) continue;
        print_heading(topic);
        for (const auto& flag : flags) {
            if (flag.topic == topic.name) print_flag(flag);
        }
        if (!selected.empty()) {
            std::cout << '\n' << topic.guidance << '\n';
            example = topic.example;
        }
    }
    std::cout << "\nTry this from the extracted project directory\n  " << example << '\n';
}

}  // namespace sweepglass
