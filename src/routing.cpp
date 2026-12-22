#include "routing.hpp"
#include "numeric.hpp"

#include <algorithm>

namespace sweepglass {

Channel resolve_channel(Channel channel, const WaveInfo& wave, const std::string& flag) {
    if (channel.mode == ChannelMode::speaker) {
        if (!wave.channel_mask) {
            throw UsageError(flag + " " + channel.label() + " needs a declared speaker mask. "
                             "Select a channel by number instead.");
        }
        const auto bit = std::uint32_t{1} << channel.index;
        if (!(wave.channel_mask & bit)) {
            throw UsageError(flag + " " + channel.label() + " is absent from the WAV speaker mask");
        }
        channel = {ChannelMode::number, 1 + channel_count(wave.channel_mask & (bit - 1))};
    }
    if (channel.index > wave.channels) {
        throw UsageError(flag + " exceeds WAV channel count (" + std::to_string(wave.channels) + ")");
    }
    return channel;
}

std::string Routing::weights_json() const {
    std::string result = "[";
    for (double weight : loudness_weights) {
        if (result.size() > 1) result += ", ";
        result += number(weight);
    }
    return result + "]";
}

namespace {

std::vector<double> program_weights(const WaveInfo& wave) {
    if (!wave.channel_mask) {
        if (wave.channels <= 2) return std::vector<double>(wave.channels, 1);
        throw UsageError("--loudness-mode program needs a speaker mask for more than two channels");
    }
    std::vector<double> weights;
    for (unsigned c = 1; c <= wave.channels; ++c) {
        const auto name = speaker_name(wave.channel_mask, c);
        if (name == "FL" || name == "FR" || name == "FC") weights.push_back(1);
        else if (name == "LFE") weights.push_back(0);
        else if (name == "SL" || name == "SR" || name == "BL" || name == "BR") weights.push_back(1.41);
        else throw UsageError("--loudness-mode program supports FL, FR, FC, LFE, SL, SR, BL and BR");
    }
    if (std::none_of(weights.begin(), weights.end(), [](double w) { return w > 0; })) {
        throw UsageError("--loudness-mode program needs at least one non-LFE channel");
    }
    return weights;
}

}  // namespace

Routing resolve_routes(const Options& opts, const WaveInfo& wave) {
    Routing routes{resolve_channel(opts.channel, wave, "--channel"), std::nullopt, {}};
    if (opts.pair) {
        const auto left = resolve_channel(opts.pair->left, wave, "--pair").index;
        const auto right = resolve_channel(opts.pair->right, wave, "--pair").index;
        if (left == right) throw UsageError("--pair must select two distinct stored channels");
        routes.pair = PairIndices{left, right};
    } else if (wave.channels == 2) {
        routes.pair = PairIndices{1, 2};
    } else if (opts.needs_pair()) {
        const std::string hint = wave.channels > 2
            ? ". Use --pair LEFT,RIGHT to choose two channels from this recording." : "";
        if (opts.loudness_mode == "pair") {
            throw UsageError("--loudness-mode pair requires exactly two WAV channels" + hint);
        }
        if (opts.aligning()) {
            throw UsageError("--aligned-audio, --lag-samples and --invert-right require exactly two WAV channels" + hint);
        }
        if (!opts.delay_csv.empty()) throw UsageError("--delay requires exactly two WAV channels" + hint);
        if (!opts.coherence_csv.empty()) throw UsageError("--coherence requires exactly two WAV channels" + hint);
        throw UsageError("--stereo and --channel mid or side require exactly two WAV channels" + hint);
    }
    if (opts.loudness_mode == "program") {
        routes.loudness_weights = program_weights(wave);
    } else if (opts.loudness_mode == "pair") {
        routes.loudness_weights.assign(wave.channels, 0);
        routes.loudness_weights[routes.pair->left - 1] = 1;
        routes.loudness_weights[routes.pair->right - 1] = 1;
    }
    return routes;
}

}  // namespace sweepglass
