#include "summary.hpp"

#include "features.hpp"
#include "interrupt.hpp"
#include "numeric.hpp"
#include "peak_filter.hpp"
#include "spectrum.hpp"

#include <cmath>
#include <optional>
#include <sstream>
#include <stdexcept>

namespace sweepglass {
namespace {

std::string optional_value(std::optional<double> value) {
    return value && std::isfinite(*value) ? number(*value) : "null";
}

std::string db(double amplitude) {
    return amplitude > 0 ? number(dbfs(amplitude)) : "null";
}

std::vector<Peak> aggregate_peaks(const std::vector<double>& amplitudes, const Options& opts,
                                  unsigned rate, const Selection& region) {
    const bool filter = opts.prominence_db || opts.peak_spacing_hz > 0;
    const auto count = filter ? (region.bins() + 1) / 2 : opts.top;
    const auto ranked = peaks(amplitudes, count, floor_amplitude(opts.floor_db),
                              region.first_bin, region.last_bin);
    if (!filter) return ranked;
    PeakFilter select(opts.fft, rate, opts.prominence_db, opts.peak_spacing_hz);
    return select.apply(amplitudes, ranked, opts.top);
}

}  // namespace

std::string summary_json(const Options& opts, const WaveInfo& wave, const Selection& region,
                         const Routing& routes, const ChannelStats& stats, const Welch& spectrum) {
    if (stats.samples != region.samples || spectrum.frames() != region.frames) {
        throw std::logic_error("incomplete measurements for summary");
    }
    std::vector<double> amplitudes(opts.fft / 2 + 1);
    for (unsigned k = 0; k <= opts.fft / 2; ++k) {
        amplitudes[k] = spectrum.rms_amplitude(k);
    }
    const auto band = spectral_features(amplitudes, opts.window, wave.rate,
                                        region.first_bin, region.last_bin);
    const auto peaks = aggregate_peaks(amplitudes, opts, wave.rate, region);
    const double band_rms = std::sqrt(band.band_power);
    const double bin_hz = static_cast<double>(wave.rate) / opts.fft;
    const auto last = (region.frames - 1) * opts.hop;
    const auto tail = region.samples >= opts.window ? region.samples - opts.window - last : 0;
    const auto padded = region.samples < opts.window ? opts.window - region.samples : 0;
    // String-valued fields come from fixed names, validated speaker codes or
    // unsigned channel numbers. Paths and arbitrary file metadata stay out.
    std::ostringstream out;
    out << "{\n  \"version\": \"" << version << "\",\n"
        << "  \"sample_rate_hz\": " << wave.rate << ",\n"
        << "  \"channel\": \"" << opts.channel.label() << "\",\n";
    if (opts.channel.requires_pair()) {
        out << "  \"pair\": {\"left\": " << routes.pair->left
            << ", \"right\": " << routes.pair->right << "},\n";
    }
    out << "  \"selection\": {\n"
        << "    \"start_sample\": " << region.start << ",\n"
        << "    \"end_sample_exclusive\": " << region.start + region.samples << ",\n"
        << "    \"samples\": " << region.samples << "\n  },\n"
        << "  \"stft\": {\n"
        << "    \"window\": \"periodic_hann\",\n"
        << "    \"fft\": " << opts.fft << ",\n"
        << "    \"window_samples\": " << opts.window << ",\n"
        << "    \"hop\": " << opts.hop << ",\n"
        << "    \"frames\": " << region.frames << ",\n"
        << "    \"bin_hz\": " << number(bin_hz) << ",\n"
        << "    \"ignored_tail_samples\": " << tail << ",\n"
        << "    \"padded_samples\": " << padded << "\n  },\n"
        << "  \"signal\": {\n"
        << "    \"minimum\": " << number(stats.minimum) << ",\n"
        << "    \"maximum\": " << number(stats.maximum) << ",\n"
        << "    \"dc_offset\": " << number(stats.dc_offset) << ",\n"
        << "    \"rms\": " << number(stats.rms) << ",\n"
        << "    \"rms_dbfs\": " << db(stats.rms) << ",\n"
        << "    \"ac_rms\": " << number(stats.ac_rms) << ",\n"
        << "    \"peak\": " << number(stats.peak) << ",\n"
        << "    \"peak_dbfs\": " << db(stats.peak) << ",\n"
        << "    \"peak_sample\": " << region.start + stats.peak_index << ",\n"
        << "    \"zero_samples\": " << stats.zero_samples << ",\n"
        << "    \"crest_db\": " << (stats.rms > 0 ? db(stats.peak / stats.rms) : "null") << "\n  },\n"
        << "  \"band\": {\n"
        << "    \"first_bin\": " << region.first_bin << ",\n"
        << "    \"last_bin\": " << region.last_bin << ",\n"
        << "    \"mean_power\": " << number(band.band_power) << ",\n"
        << "    \"rms\": " << number(band_rms) << ",\n"
        << "    \"rms_dbfs\": " << db(band_rms) << ",\n"
        << "    \"centroid_hz\": " << optional_value(band.centroid_hz) << ",\n"
        << "    \"bandwidth_hz\": " << optional_value(band.bandwidth_hz) << ",\n"
        << "    \"rolloff_hz\": " << optional_value(band.rolloff_hz) << ",\n"
        << "    \"flatness\": " << optional_value(band.flatness) << "\n  },\n"
        << "  \"peaks\": [";
    for (std::size_t i = 0; i < peaks.size(); ++i) {
        if (i % 1024 == 0) check_interrupted();
        const auto peak = peaks[i];
        const auto k = static_cast<unsigned>(peak.bin);
        const auto bin = spectrum.at(k);
        const auto center = region.start + bin.max_frame * opts.hop + opts.window / 2;
        out << (i ? ",\n" : "\n") << "    {\"rank\": " << i + 1 << ", \"bin\": " << k
            << ", \"frequency_hz\": " << number(bin_hz * k)
            << ", \"rms_amplitude\": " << number(peak.amplitude)
            << ", \"dbfs\": " << db(peak.amplitude)
            << ", \"max_amplitude\": " << number(bin.max_amplitude)
            << ", \"max_frame\": " << bin.max_frame
            << ", \"max_time_s\": " << number(static_cast<double>(center) / wave.rate) << "}";
    }
    if (!peaks.empty()) out << "\n  ";
    out << "]\n}\n";
    return out.str();
}

}  // namespace sweepglass
