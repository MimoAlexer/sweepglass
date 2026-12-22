#pragma once

#include "axis.hpp"
#include "level_scale.hpp"

#include <array>
#include <cstdint>
#include <cstdio>
#include <string>
#include <vector>

namespace sweepglass {

class PngSink;
class ReassignedGrid;
class ReassignedFrame;
using Color = std::array<unsigned char, 3>;
inline constexpr std::array<Color, 9> palette_stops{{
    {7, 12, 29}, {22, 31, 68}, {42, 57, 111}, {48, 87, 143},
    {34, 125, 157}, {36, 164, 157}, {108, 200, 150}, {232, 222, 125}, {255, 249, 211}
}};

struct ImageSize {
    std::uint32_t width;
    std::uint32_t height;
};

struct ImagePlan {
    static constexpr std::uint64_t limit_width = 1048576;
    static constexpr std::uint64_t limit_pixels = 128u * 1024u * 1024u;
    std::uint64_t width;
    std::uint32_t height;
    // Evaluate the limit before multiplication for very long RF64 plans.
    bool fits() const { return width && height && width <= limit_width && width <= limit_pixels / height; }
    std::uint64_t pixels() const { return fits() ? width * height : 0; }
};

ImagePlan plan_image(std::uint64_t frames, unsigned bins, ImageSize limits);

// A maximum over each pixel's source rectangle preserves brief transients.
// The levels array uses one byte per pixel even for an RGB PNG.
class Heatmap {
public:
    Heatmap(std::uint64_t frames, unsigned first, unsigned last, ImageSize limits,
            double floor_db, bool logarithmic, double ceiling_db = 0);
    void add(std::uint64_t index, const std::vector<double>& amplitudes);
    void add_reassigned(std::uint64_t index, const std::vector<double>& amplitudes,
                        const ReassignedFrame& positions, const ReassignedGrid& grid);
    const FrequencyAxis& axis() const { return axis_; }
    ImageSize size() const { return size_; }
    void write(PngSink& file, const std::string& description) const;
private:
    unsigned char level(double amplitude) const;
    std::uint64_t frames_;
    FrequencyAxis axis_;
    ImageSize size_;
    LevelScale levels_db_;
    double floor_linear_;
    std::vector<unsigned char> levels_;
};

}  // namespace sweepglass
