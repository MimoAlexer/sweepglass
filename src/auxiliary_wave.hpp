#pragma once

#include "routing.hpp"

#include <filesystem>
#include <stdexcept>
#include <string>

namespace sweepglass {

// Each auxiliary WAV has its own cursor and channel selection. No route
// from the primary recording is inherited, even if both paths are equal.
class AuxiliaryWave {
public:
    AuxiliaryWave(const std::filesystem::path& path, bool allow_float, unsigned rate,
                  Channel requested, const std::string& flag, const std::string& selector)
        : reader_(open(path, allow_float, flag)) {
        if (info().rate != rate) throw UsageError(flag + " and input WAV must have the same sample rate");
        channel_ = resolve_channel(requested, info(), selector);
        if (channel_.requires_pair()) {
            if (info().channels != 2) throw UsageError(selector + " mid or side needs a stereo " + flag);
            reader_.set_pair(1, 2);
        }
    }

    WaveReader& reader() { return reader_; }
    const WaveInfo& info() const { return reader_.info(); }
    Channel channel() const { return channel_; }

private:
    static WaveReader open(const std::filesystem::path& path, bool allow_float, const std::string& flag) {
        try {
            return WaveReader(path, false, allow_float);
        } catch (const std::runtime_error& e) {
            throw std::runtime_error(flag + ": " + e.what());
        }
    }

    WaveReader reader_;
    Channel channel_;
};

}  // namespace sweepglass
