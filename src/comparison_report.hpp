#pragma once

#include "comparison_meter.hpp"
#include "numeric.hpp"
#include "options.hpp"

#include <cstdint>
#include <optional>
#include <sstream>
#include <string>

namespace sweepglass {

// All offsets address the paired selection. Retain both starting indices so
// a reader can map each offset to its absolute sample in either recording.
inline std::string comparison_json(const Options& opts, unsigned rate, std::uint64_t start,
                                   std::uint64_t reference_start, const ComparisonStats& stats) {
    const auto offset = [](std::optional<std::uint64_t> value) {
        return value ? std::to_string(*value) : std::string("null");
    };
    const auto measurement = [](std::optional<double> value) {
        return value ? number(*value) : std::string("null");
    };
    std::ostringstream out;
    out << "{\n  \"version\": \"" << version << "\",\n"
        << "  \"sample_rate_hz\": " << rate << ",\n"
        << "  \"channel\": \"" << opts.signal_label() << "\",\n"
        << "  \"reference_channel\": \"" << opts.reference_channel.label() << "\",\n"
        << "  \"start_sample\": " << start << ",\n"
        << "  \"reference_start_sample\": " << reference_start << ",\n"
        << "  \"samples\": " << stats.samples << ",\n"
        << "  \"changed_samples\": " << stats.changed_samples << ",\n"
        << "  \"error_limit\": " << number(opts.tolerance()) << ",\n"
        << "  \"within_limit\": " << (stats.exceeded_samples == 0 ? "true" : "false") << ",\n"
        << "  \"exceeded_samples\": " << stats.exceeded_samples << ",\n"
        << "  \"first_exceeded_offset\": " << offset(stats.first_exceeded_offset) << ",\n"
        << "  \"last_exceeded_offset\": " << offset(stats.last_exceeded_offset) << ",\n"
        << "  \"reference_rms\": " << number(stats.reference_rms) << ",\n"
        << "  \"input_rms\": " << number(stats.input_rms) << ",\n"
        << "  \"difference_rms\": " << number(stats.difference_rms) << ",\n"
        << "  \"difference_peak\": " << number(stats.difference_peak) << ",\n"
        << "  \"peak_offset\": " << stats.peak_offset << ",\n"
        << "  \"difference_mean\": " << number(stats.difference_mean) << ",\n"
        << "  \"difference_mae\": " << number(stats.difference_mae) << ",\n"
        << "  \"level_change_db\": " << measurement(stats.level_change_db) << ",\n"
        << "  \"signal_error_db\": " << measurement(stats.signal_error_db) << ",\n"
        << "  \"correlation\": " << measurement(stats.correlation) << "\n}\n";
    return out.str();
}

}  // namespace sweepglass
