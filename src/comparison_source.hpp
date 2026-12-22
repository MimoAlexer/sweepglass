#pragma once

#include "auxiliary_wave.hpp"
#include "selection.hpp"

namespace sweepglass {

class ComparisonSource {
public:
    ComparisonSource(const Options& opts, unsigned rate, const Selection& region)
        : wave_(opts.reference, opts.allow_float, rate, opts.reference_channel, "--reference", "--reference-channel"),
          start_(opts.reference_start.value_or(region.start)) {
        if (start_ > info().samples || region.samples > info().samples - start_) {
            throw UsageError("--reference is too short for the selected interval and --reference-start");
        }
        if (!opts.inspect) wave_.reader().seek(start_);
    }

    const WaveInfo& info() const { return wave_.info(); }
    std::uint64_t start() const { return start_; }

    void read(AudioFrame& frame, std::size_t samples, std::size_t retained) {
        try {
            wave_.reader().read(frame, wave_.channel(), samples, retained);
        } catch (const std::runtime_error& e) {
            throw std::runtime_error(std::string("--reference: ") + e.what());
        }
    }

private:
    AuxiliaryWave wave_;
    std::uint64_t start_;
};

}  // namespace sweepglass
