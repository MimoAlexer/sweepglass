#pragma once

#include <cstddef>
#include <optional>
#include <vector>

namespace sweepglass {

struct Features {
    double rms;         // Linear RMS of the valid, unwindowed samples.
    double peak;        // Maximum absolute value of those same samples.
    double band_power;  // Mean-square contribution of the selected Hann bins.
    std::optional<double> centroid_hz;
    std::optional<double> bandwidth_hz;  // Power-weighted population deviation.
    std::optional<double> rolloff_hz;    // First bin reaching 85% of band power.
    std::optional<double> flatness;      // Geometric / arithmetic mean bin power.
};

// Same normalization as Features::band_power, without computing descriptors.
double band_power(const std::vector<double>& amplitudes, std::size_t first_bin, std::size_t last_bin,
                  std::size_t window = 0);

// Spectral descriptors of one coherent-amplitude grid or the per-bin RMS
// amplitudes of many frames. Time-domain rms and peak are left at zero.
Features spectral_features(const std::vector<double>& amplitudes, unsigned window, unsigned rate,
                           std::size_t first_bin, std::size_t last_bin);

// samples and amplitudes describe one frame, with the latter supplied by
// Spectrum::analyze. Only the first valid samples count toward RMS and peak.
// Frequency statistics use [first_bin, last_bin] inclusive, with no dB floor.
// Zero band power leaves all four spectral descriptors empty.
Features features(const std::vector<double>& samples, std::size_t valid,
                  const std::vector<double>& amplitudes, unsigned rate,
                  std::size_t first_bin, std::size_t last_bin);

}  // namespace sweepglass
