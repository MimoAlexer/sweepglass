#include "plot.hpp"
#include "band_layout.hpp"
#include "drawing.hpp"
#include "numeric.hpp"

#include <algorithm>
#include <cmath>
#include <iomanip>
#include <sstream>
#include <stdexcept>

namespace sweepglass {
namespace {

using drawing::ink;
using drawing::muted;
using drawing::label;
using drawing::line;

constexpr double left = 125, right = 1277, top = 168, bottom = 636;

std::string compact(double value) {
    if (value == 0) return "0";
    std::ostringstream out;
    // Axes also handle very low sample rates and tiny display ranges.
    if (std::abs(value) < 0.001 || std::abs(value) >= 1e6) {
        out << std::scientific << std::setprecision(2) << value;
        return out.str();
    }
    const int places = std::max(0, 3 - static_cast<int>(std::floor(std::log10(std::abs(value)))));
    out << std::fixed << std::setprecision(places) << value;
    auto text = out.str();
    if (places) {
        while (text.back() == '0') text.pop_back();
        if (text.back() == '.') text.pop_back();
    }
    return text;
}

std::string level(double power) {
    if (power == 0) return "silence";
    std::ostringstream out;
    out << std::fixed << std::setprecision(2) << 10 * std::log10(power) << " dBFS";
    return out.str();
}

void axes(std::ostream& svg, const LevelScale& levels, double ceiling) {
    svg << "<rect x=\"125\" y=\"168\" width=\"1152\" height=\"468\" fill=\"#0f2639\"/>\n";
    for (unsigned i = 0; i <= 6; ++i) {
        const auto y = top + (bottom - top) * i / 6;
        line(svg, left, y, right, y, "#d3ebf7", .18);
        label(svg, left - 16, y + 6, levels.label(i), "end", 16, muted);
    }
    const auto unit = levels.relative() ? "Band power (dB relative to " + number(ceiling) + " dBFS)"
                                        : "Band power (dBFS)";
    label(svg, left, top - 20, unit, "start", 16, ink, true);
    svg << "<rect x=\"858\" y=\"135\" width=\"24\" height=\"13\" rx=\"2\" fill=\"#27b5a5\"/>\n"
           "<path d=\"M1038 142h24\" stroke=\"#dc8d1e\" stroke-width=\"4\"/>\n";
    label(svg, 893, top - 20, "Average", "start", 16, muted);
    label(svg, 1073, top - 20, "Strongest frame", "start", 16, muted);
}

bool draw_band(std::ostream& svg, const BandSummary& row, const BandSlot& slot,
               const Options& opts, const Selection& region, unsigned rate) {
    const auto group = row.index ? std::to_string(*row.index) : "dc";
    const auto name = row.index ? compact(row.center_hz) : "DC";
    const auto sample = region.start + row.max_frame * opts.hop + opts.window / 2;
    const double time = static_cast<double>(sample) / rate;
    const double y = BandLayout::y(row.mean_power, opts.display_floor(), opts.ceiling_db);
    const double cap = BandLayout::y(row.max_power, opts.display_floor(), opts.ceiling_db);
    const bool visible = row.max_power > 0 && 10 * std::log10(row.max_power) > opts.display_floor();
    const double start = slot.center - slot.width / 2;
    if (slot.tick) {
        line(svg, slot.center, top, slot.center, bottom, "#d3ebf7", .09);
        line(svg, slot.center, bottom, slot.center, bottom + 8, muted);
        label(svg, slot.center, bottom + 33, name, "middle", 16, muted);
    }
    svg << "<g class=\"band\" data-index=\"" << group << "\" data-center-hz=\""
        << number(row.center_hz) << "\" data-first-bin=\"" << row.first_bin
        << "\" data-last-bin=\"" << row.last_bin << "\" data-mean-power=\""
        << number(row.mean_power) << "\" data-max-power=\"" << number(row.max_power)
        << "\" data-max-frame=\"" << row.max_frame << "\" data-max-time-s=\""
        << number(time) << "\">\n<title>" << name << (row.index ? " Hz" : "")
        << " | bins " << row.first_bin << " to " << row.last_bin
        << " | mean " << level(row.mean_power) << " | max " << level(row.max_power)
        << " | frame " << row.max_frame << " at " << number(time) << " s</title>\n"
        // A hit target keeps quiet and zero-power bands accessible in SVG viewers.
        << "<rect x=\"" << start << "\" y=\"168\" width=\"" << slot.width
        << "\" height=\"468\" fill=\"#ffffff\" fill-opacity=\"0\"/>\n"
        << "<rect class=\"mean\" x=\"" << start << "\" y=\"" << y
        << "\" width=\"" << slot.width << "\" height=\"" << bottom - y
        << "\" fill=\"#4ccebe\"/>\n";
    if (visible) {
        svg << "<line class=\"maximum\" x1=\"" << start << "\" x2=\"" << start + slot.width
            << "\" y1=\"" << cap << "\" y2=\"" << cap
            << "\" stroke=\"#ffca7a\" stroke-width=\"3.2\"/>\n";
    }
    svg << "</g>\n";
    return visible;
}

}  // namespace

void write_band_plot(Output* file, const Options& opts, const WaveInfo& wave,
                     const Selection& region, const OctaveBands& bands) {
    std::vector<BandSummary> rows;
    rows.reserve(bands.size());
    for (std::size_t i = 0; i < bands.size(); ++i) rows.push_back(bands.at(i));
    if (rows.empty()) throw std::logic_error("empty band chart");
    const BandLayout layout(rows, opts.bands_per_octave);
    const auto channel = wave.channels == 1 && opts.channel.mode == ChannelMode::mix
        ? std::string("mono") : "channel " + opts.signal_label();
    const auto samples = "Samples [" + std::to_string(region.start) + ", "
                       + std::to_string(region.start + region.samples) + ")";
    const auto count = std::to_string(rows.size()) + (rows.size() == 1 ? " band" : " bands");
    const auto settings = "Hann " + std::to_string(opts.window) + "   /   FFT "
                        + std::to_string(opts.fft) + "   /   Hop " + std::to_string(opts.hop)
                        + "   /   " + std::to_string(bands.frames())
                        + (bands.frames() == 1 ? " frame" : " frames");

    std::ostringstream svg;
    svg << std::fixed << std::setprecision(4)
        << R"(<svg xmlns="http://www.w3.org/2000/svg" width="1440" height="780" viewBox="0 0 1440 780" role="img" aria-labelledby="title description">
<title id="title">Power by frequency band</title>
<desc id="description">Teal bars show mean power and gold lines show the strongest frame in each band. The horizontal axis uses logarithmic band centers with DC separate. )"
        << channel << ". " << samples << ".</desc>\n"
        << "<rect width=\"1440\" height=\"780\" fill=\"#f6f8fa\"/>\n"
        << "<g font-family=\"DejaVu Sans, sans-serif\">\n";
    label(svg, left, 53, "Power by frequency band", "start", 32, ink, true);
    label(svg, right, 50, "SWEEPGLASS", "end", 17, drawing::accent, true);
    label(svg, left, 89, std::to_string(wave.rate) + " Hz   /   " + wave.precision()
          + "   /   " + channel, "start", 17, muted);
    label(svg, right, 89, settings, "end", 17, muted);
    axes(svg, LevelScale(opts.display_floor(), opts.ceiling_db), opts.ceiling_db);
    if (!rows.front().index && rows.size() > 1) line(svg, 207, top, 207, bottom, "#d3ebf7", .34);
    svg << "<g id=\"bands\" data-divisions=\"" << opts.bands_per_octave
        << "\" data-floor-db=\"" << number(opts.display_floor()) << "\" data-ceiling-db=\"" << number(opts.ceiling_db)
        << "\" data-frames=\"" << bands.frames() << "\">\n";
    bool visible = false, nonzero = false;
    for (std::size_t i = 0; i < rows.size(); ++i) {
        visible |= draw_band(svg, rows[i], layout.at(i), opts, region, wave.rate);
        nonzero |= rows[i].max_power > 0;
    }
    svg << "</g>\n";
    if (!visible) {
        label(svg, 701, 385, nonzero ? "All bands are at or below the display floor"
                                     : "No energy in the selected bins",
              "middle", 21, "#d3ebf7", true);
    }
    const auto scale = opts.bands_per_octave == 1 ? std::string("1 band per octave")
                     : std::to_string(opts.bands_per_octave) + " bands per octave";
    label(svg, 701, 711, "Band center (Hz)   /   " + scale, "middle", 18, ink, true);
    label(svg, left, 751, samples, "start", 15, muted);
    label(svg, right, 751, count + "   /   Bins " + std::to_string(region.first_bin)
          + " to " + std::to_string(region.last_bin), "end", 15, muted);
    svg << "</g>\n</svg>\n";
    file->write(svg.str());
}

}  // namespace sweepglass
