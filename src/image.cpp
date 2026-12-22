#include "image.hpp"
#include "geometry.hpp"
#include "plot.hpp"
#include "reassigned_frame.hpp"
#include "reassigned_grid.hpp"
#include "spectrum.hpp"

#include <algorithm>
#include <array>
#include <cmath>
#include <stdexcept>
#include <zlib.h>

namespace sweepglass {
namespace {

using Byte = unsigned char;
using Palette = std::array<Color, 256>;

Palette make_palette() {
    const auto& stops = palette_stops;
    Palette palette{};
    for (std::size_t i = 0; i < palette.size(); ++i) {
        const double position = 8.0 * static_cast<double>(i) / 255;
        const auto left = std::min(7u, static_cast<unsigned>(position));
        const double t = position - left;
        for (unsigned c = 0; c < 3; ++c) {
            palette[i][c] = static_cast<Byte>(std::lround((1 - t) * stops[left][c] + t * stops[left + 1][c]));
        }
    }
    return palette;
}

void be32(Byte* out, std::uint32_t value) {
    for (int i = 3; i >= 0; --i) {
        out[i] = static_cast<Byte>(value & 0xff);
        value >>= 8;
    }
}

void put(PngSink& file, const void* ptr, std::size_t length) {
    file.write(ptr, length);
}

void chunk(PngSink& file, const char* name, const Byte* data, unsigned length) {
    Byte word[4];
    be32(word, length);
    put(file, word, 4);
    put(file, name, 4);
    put(file, data, length);
    auto crc = crc32(0, reinterpret_cast<const Byte*>(name), 4);
    if (length) crc = crc32(crc, data, length);
    be32(word, static_cast<std::uint32_t>(crc));
    put(file, word, 4);
}

// Stream scanlines into one zlib stream split across bounded-size IDAT chunks.
class Encoder {
public:
    explicit Encoder(PngSink& file) : file_(file) {
        if (deflateInit(&z_, Z_BEST_SPEED) != Z_OK) throw std::runtime_error("zlib initialization failed");
    }
    ~Encoder() { deflateEnd(&z_); }
    Encoder(const Encoder&) = delete;
    Encoder& operator=(const Encoder&) = delete;
    void push(Byte* ptr, unsigned length) {
        z_.next_in = ptr;
        z_.avail_in = length;
        do {
            z_.next_out = block_.data();
            z_.avail_out = static_cast<unsigned>(block_.size());
            const int result = deflate(&z_, length ? Z_NO_FLUSH : Z_FINISH);
            if (result != Z_OK && result != Z_STREAM_END) throw std::runtime_error("zlib compression failed");
            const unsigned used = static_cast<unsigned>(block_.size()) - z_.avail_out;
            if (used) chunk(file_, "IDAT", block_.data(), used);
            if (result == Z_STREAM_END) return;
        } while (z_.avail_in || length == 0);
    }
private:
    PngSink& file_;
    z_stream z_{};
    std::array<Byte, 65536> block_{};
};

}  // namespace

ImagePlan plan_image(std::uint64_t frames, unsigned bins, ImageSize limits) {
    return {limits.width ? std::min<std::uint64_t>(frames, limits.width) : frames,
            limits.height ? std::min(bins, limits.height) : bins};
}

Heatmap::Heatmap(std::uint64_t frames, unsigned first, unsigned last, ImageSize limits,
                 double floor_db, bool logarithmic, double ceiling_db)
    : frames_(frames), axis_(first, last, limits.height, logarithmic),
      levels_db_(floor_db, ceiling_db), floor_linear_(floor_amplitude(floor_db)) {
    const auto plan = plan_image(frames, axis_.bins(), limits);
    if (!plan.fits()) {
        throw std::runtime_error("PNG exceeds limits (1,048,576 columns, 128 Mi pixels). "
                                 "Choose --max-width and/or --max-height.");
    }
    size_ = {static_cast<std::uint32_t>(plan.width), plan.height};
    levels_.resize(static_cast<std::size_t>(plan.pixels()));
}

void Heatmap::add(std::uint64_t index, const std::vector<double>& amplitudes) {
    const auto x = plot_column(index, size_.width, frames_, false);
    for (unsigned row = 0; row < size_.height; ++row) {
        const auto span = axis_.row(row);
        double a = amplitudes[span.first];
        for (unsigned k = span.first + 1; k <= span.last; ++k) a = std::max(a, amplitudes[k]);
        if (a < floor_linear_) continue;
        const auto y = size_.height - 1 - row;
        auto& pixel = levels_[y * size_.width + x];
        pixel = std::max(pixel, level(a));
    }
}

unsigned char Heatmap::level(double amplitude) const {
    const double t = levels_db_.normalized(dbfs(amplitude));
    return static_cast<Byte>(std::lround(255 * t));
}

void Heatmap::add_reassigned(std::uint64_t index, const std::vector<double>& amplitudes,
                             const ReassignedFrame& positions, const ReassignedGrid& grid) {
    // Accumulate directly into the bounded output image. A point can land
    // before or after the current column, so no column is finalized early.
    const auto end = axis_.first() + axis_.bins();
    for (unsigned k = axis_.first(); k < end; ++k) {
        if (amplitudes[k] < floor_linear_) continue;
        const auto point = positions.at(k);
        if (!point.valid) continue;
        const auto rows = grid.rows(point.frequency_hz);
        if (!rows) continue;
        const auto x = grid.column(index, point.sample_offset);
        const auto intensity = level(amplitudes[k]);
        for (unsigned row = rows->first; row <= rows->last; ++row) {
            const auto y = size_.height - 1 - row;
            auto& pixel = levels_[y * size_.width + x];
            pixel = std::max(pixel, intensity);
        }
    }
}

void Heatmap::write(PngSink& file, const std::string& description) const {
    constexpr Byte signature[] = {137, 80, 78, 71, 13, 10, 26, 10};
    put(file, signature, sizeof signature);
    Byte header[13]{};
    be32(header, size_.width);
    be32(header + 4, size_.height);
    header[8] = 8;  // bits per color
    header[9] = 2;  // RGB
    chunk(file, "IHDR", header, sizeof header);
    const std::string text = std::string("Description") + '\0' + description;
    chunk(file, "tEXt", reinterpret_cast<const Byte*>(text.data()), static_cast<unsigned>(text.size()));
    const auto palette = make_palette();
    std::vector<Byte> row(1 + 3 * size_.width);  // byte 0 = PNG filter None
    Encoder encoder(file);
    for (std::uint32_t y = 0; y < size_.height; ++y) {
        for (std::uint32_t x = 0; x < size_.width; ++x) {
            const Color& color = palette[levels_[y * size_.width + x]];
            std::copy(color.begin(), color.end(), row.data() + 1 + 3 * x);
        }
        encoder.push(row.data(), static_cast<unsigned>(row.size()));
    }
    encoder.push(nullptr, 0);
    chunk(file, "IEND", nullptr, 0);
}

}  // namespace sweepglass
