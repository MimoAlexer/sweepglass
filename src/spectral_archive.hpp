#pragma once

#include "feature_rows.hpp"
#include "mel.hpp"
#include "output.hpp"
#include "selection.hpp"
#include "zip_stream.hpp"

namespace sweepglass {

// The caller streams the very same complex rows used by --complex-matrix.
// Time axes are generated after the last row in bounded blocks.
class SpectralArchive {
public:
    SpectralArchive(Output& file, const Options& opts, const Selection& region, unsigned rate);
    void append(const unsigned char* data, std::size_t bytes) { stream_.write(data, bytes); }
    void finish();

private:
    ZipStream stream_;
    Selection region_;
    unsigned rate_, hop_, window_;
};

// Features from a single frame are contiguous in one NPY row. Hold only
// those Mel and MFCC values still waiting for a centered time difference.
class FeatureArchive {
public:
    FeatureArchive(Output& file, const Options& opts, const Selection& region, unsigned rate,
                   const std::vector<MelBand>& filters);
    void add(const std::vector<long double>& power, const std::vector<double>& coefficients) {
        rows_.add(power, coefficients);
    }
    void emit(std::uint64_t frame, const std::vector<double>& delta,
              const std::vector<double>& acceleration);
    void finish();

private:
    ZipStream stream_;
    Selection region_;
    unsigned rate_, hop_, window_;
    FeatureRows rows_;
    std::vector<unsigned char> bytes_;
    std::uint64_t written_ = 0;
};

}  // namespace sweepglass
