#include "spectral_archive.hpp"

#include "interrupt.hpp"
#include "matrix.hpp"
#include "numeric.hpp"

#include <stdexcept>
#include "little_endian.hpp"

#include <algorithm>
#include <array>
#include <sstream>
#include <string>
#include <type_traits>

namespace sweepglass {
namespace {

void start(ZipStream& out, const char* name, const std::array<unsigned char, 128>& header) {
    out.begin(name);
    out.write(header.data(), header.size());
}

// Only fixed spellings and validated speaker/channel labels reach the JSON.
// Never embed file names or arbitrary tags from a source recording.
std::string metadata(const Options& opts, const Selection& region, unsigned rate, bool features) {
    std::ostringstream out;
    out << "{\"version\":\"" << version << "\",\"sample_rate_hz\":" << rate
        << ",\"channel\":\"" << opts.signal_label() << "\",\"window\":\"periodic_hann\""
        << ",\"fft\":" << opts.fft << ",\"window_samples\":" << opts.window
        << ",\"hop\":" << opts.hop << ",\"start_sample\":" << region.start
        << ",\"end_sample_exclusive\":" << region.start + region.samples
        << ",\"frames\":" << region.frames << ",\"bins\":" << region.bins()
        << ",\"first_bin\":" << region.first_bin << ",\"last_bin\":" << region.last_bin;
    if (features) {
        const auto b = opts.mel_bands, c = opts.mfcc_count;
        out << ",\"mel_bands\":" << b << ",\"mfcc_count\":" << c
            << ",\"mfcc_floor_db\":" << number(opts.mfcc_floor_db)
            << ",\"delta_radius\":" << opts.delta_radius
            << ",\"mel_scale\":\"700*expm1(uniform_log1p_hz_over_700)\""
            << ",\"power\":\"peak_one_triangles_in_hz_mean_square\""
            << ",\"mfcc\":\"orthonormal_dct_ii_natural_log_power\""
            << ",\"differences\":\"per_hop_regression_replicated_edges\""
            << ",\"column_ranges\":{\"mel_power\":[0," << b << "],\"mfcc\":["
            << b << ',' << b + c << "],\"delta\":[" << b + c << ',' << b + 2 * c
            << "],\"acceleration\":[" << b + 2 * c << ',' << b + 3 * c << "]}}\n";
    } else {
        out << ",\"normalization\":\"one_sided_peak_amplitude\"}\n";
    }
    return out.str();
}

template<unsigned Width, class Value>
void axis(ZipStream& out, const char* name, VectorType type, std::uint64_t length, Value value) {
    start(out, name, vector_header(length, type));
    constexpr unsigned block = 2048;
    std::array<unsigned char, block * Width> bytes;
    for (std::uint64_t first = 0; first < length;) {
        check_interrupted();
        const auto count = static_cast<unsigned>(std::min<std::uint64_t>(block, length - first));
        if constexpr (std::is_same_v<decltype(value(first)), double>) {
            static_assert(Width == 8);
            std::array<double, block> numbers;
            for (unsigned i = 0; i < count; ++i) numbers[i] = value(first + i);
            encode_matrix(numbers.data(), count, bytes.data());
        } else {
            for (unsigned i = 0; i < count; ++i) put_little<Width>(bytes.data() + Width * i, value(first + i));
        }
        out.write(bytes.data(), Width * count);
        first += count;
    }
    out.end();
}

void write_metadata(ZipStream& out, const std::string& json) {
    start(out, "metadata.npy", vector_header(json.size(), VectorType::bytes));
    out.write(json.data(), json.size());
    out.end();
}

void finish_archive(ZipStream& out, const Selection& region, unsigned rate, unsigned hop, unsigned window) {
    out.end();
    const auto sample = [&](std::uint64_t i) { return region.start + i * hop; };
    axis<8>(out, "start_sample.npy", VectorType::samples, region.frames, sample);
    axis<8>(out, "time_s.npy", VectorType::values, region.frames, [&](std::uint64_t i) {
        return static_cast<double>(sample(i) + window / 2) / rate;
    });
    out.finish();
}

}  // namespace

SpectralArchive::SpectralArchive(Output& file, const Options& opts, const Selection& region, unsigned rate)
    : stream_([&file](const void* p, std::size_t n) { file.write(p, n); }),
      region_(region), rate_(rate), hop_(opts.hop), window_(opts.window) {
    write_metadata(stream_, metadata(opts, region, rate, false));
    axis<4>(stream_, "bin.npy", VectorType::bins, region.bins(),
            [&](std::uint64_t i) { return region.first_bin + i; });
    const double step = static_cast<double>(rate) / opts.fft;
    axis<8>(stream_, "frequency_hz.npy", VectorType::values, region.bins(),
            [&](std::uint64_t i) { return static_cast<double>(region.first_bin + i) * step; });
    start(stream_, "spectrum.npy", matrix_header(region.frames, region.bins(), MatrixType::phasor));
}

void SpectralArchive::finish() {
    finish_archive(stream_, region_, rate_, hop_, window_);
}

FeatureArchive::FeatureArchive(Output& file, const Options& opts, const Selection& region, unsigned rate,
                               const std::vector<MelBand>& filters)
    : stream_([&file](const void* p, std::size_t n) { file.write(p, n); }),
      region_(region), rate_(rate), hop_(opts.hop), window_(opts.window),
      rows_(opts.mel_bands, opts.mfcc_count, opts.delta_radius), bytes_(8 * opts.feature_columns()) {
    if (filters.size() != opts.mel_bands) throw std::logic_error("inconsistent Mel filter dimensions");
    write_metadata(stream_, metadata(opts, region, rate, true));
    const auto edge = [&](const char* name, double MelBand::*field) {
        axis<8>(stream_, name, VectorType::values, filters.size(),
                [&](std::uint64_t i) { return filters[i].*field; });
    };
    edge("lower_hz.npy", &MelBand::lower_hz);
    edge("center_hz.npy", &MelBand::center_hz);
    edge("upper_hz.npy", &MelBand::upper_hz);
    axis<4>(stream_, "bins.npy", VectorType::bins, filters.size(),
            [&](std::uint64_t i) { return filters[i].bins; });
    start(stream_, "features.npy", matrix_header(region.frames, opts.feature_columns(), MatrixType::amplitude));
}

void FeatureArchive::emit(std::uint64_t frame, const std::vector<double>& delta,
                          const std::vector<double>& acceleration) {
    if (written_ == region_.frames) throw std::logic_error("too many feature rows");
    const auto& row = rows_.assemble(frame, delta, acceleration);
    if (row.size() != bytes_.size() / 8) throw std::logic_error("inconsistent feature dimensions");
    encode_matrix(row.data(), row.size(), bytes_.data());
    stream_.write(bytes_.data(), bytes_.size());
    ++written_;
}

void FeatureArchive::finish() {
    if (written_ != region_.frames) throw std::logic_error("incomplete feature matrix");
    finish_archive(stream_, region_, rate_, hop_, window_);
}

}  // namespace sweepglass
