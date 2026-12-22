#pragma once

#include "audio_writer.hpp"
#include "band_frame.hpp"
#include "selection.hpp"

#include <cstddef>
#include <cstdint>
#include <optional>
#include <vector>

namespace sweepglass {

// Synthesis visits the analysis lattice extended in both directions so
// every real sample gets the same coverage as an interior sample.
inline std::uint64_t synthesis_frames(const Options& o, const Selection& region) {
    if (!o.reducing_noise() && region.bins() == o.fft / 2 + 1) return 0;  // Identity bypass.
    return (o.window - 1) / o.hop + 1 + (region.samples - 1) / o.hop;
}

class BandWriter {
public:
    BandWriter(Output* kept, Output* residual, AudioClip clip, const Options& opts, const Selection& region,
               const std::vector<double>& noise);
    void write(const double* samples, std::size_t count);
    void finish(const DetectedCues* found);
    std::uint64_t clipped() const { return clipped_; }
    std::uint64_t residual_clipped() const { return residual_clipped_; }
    std::uint64_t transforms() const { return transforms_; }

private:
    void transform();
    void emit(const double* source, std::size_t count);
    double quantizable(double sample);

    std::optional<AudioWriter> writer_, residual_;
    std::optional<BandFrame> frame_;
    std::vector<double> input_, output_;
    std::vector<long double> sum_, divisor_;
    std::size_t hop_, lead_, filled_;
    std::uint64_t to_read_, to_emit_, clipped_ = 0, residual_clipped_ = 0, transforms_ = 0;
    double gain_;
};

}  // namespace sweepglass
