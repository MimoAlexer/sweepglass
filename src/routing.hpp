#pragma once

#include "options.hpp"
#include "wav.hpp"

namespace sweepglass {

struct PairIndices {
    unsigned left, right;  // One-based stored channels in the requested order.
};

struct Routing {
    Channel signal;
    std::optional<PairIndices> pair;
    // Empty for a single routed signal. Otherwise one weight per stored channel.
    std::vector<double> loudness_weights;
    std::string weights_json() const;
};

Channel resolve_channel(Channel channel, const WaveInfo& wave, const std::string& flag);
Routing resolve_routes(const Options& opts, const WaveInfo& wave);

}  // namespace sweepglass
