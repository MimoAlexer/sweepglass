#include "plot.hpp"
#include "drawing.hpp"

#include <cmath>
#include <iomanip>
#include <sstream>

namespace sweepglass {
namespace {

using drawing::label;
using drawing::line;
using drawing::ink;
using drawing::muted;
constexpr double left = 125, right = 1277, top = 150, middle = 302, bottom = 454;
constexpr double rms_top = 514, rms_base = 646;
constexpr double amplitude(double value) { return middle - (middle - top) * value; }
constexpr double level(double rms) { return rms_base - (rms_base - rms_top) * rms; }

double x_at(std::uint64_t offset, std::uint64_t count) {
    return left + (right - left) * static_cast<double>(offset) / static_cast<double>(count);
}

void axes(std::ostream& svg, std::uint64_t samples, unsigned rate) {
    // Elapsed time keeps adjacent tick labels distinct even on a very late
    // selection in an RF64 recording. The header gives exact sample bounds.
    const double duration = static_cast<double>(samples) / rate;
    const double scale = duration >= 1 ? 1 : duration >= .001 ? 1000
                       : duration >= .000001 ? 1000000 : 1000000000;
    const char* unit = scale == 1 ? "s" : scale == 1000 ? "ms" : scale == 1000000 ? "µs" : "ns";
    svg << "<g fill=\"#0f2639\"><rect x=\"125\" y=\"150\" width=\"1152\" height=\"304\"/>"
           "<rect x=\"125\" y=\"514\" width=\"1152\" height=\"132\"/></g>\n";
    const double span = duration * scale;
    const double step = std::pow(10.0, std::floor(std::log10(span / 8)));
    double interval = step;
    for (const double factor : {1., 2., 2.5, 5., 10.}) {
        interval = step * factor;
        if (interval >= span / 8) break;
    }
    const auto tick = [&](double position) {
        const auto x = left + (right - left) * (position / span);
        std::ostringstream time;
        time << std::setprecision(6) << position;
        line(svg, x, top, x, bottom, "#d3ebf7", 0.15);
        line(svg, x, rms_top, x, rms_base, "#d3ebf7", 0.15);
        line(svg, x, rms_base, x, rms_base + 7, muted);
        label(svg, x, rms_base + 32, time.str(), "middle", 16, muted);
    };
    // Leave room for the duration label at the right edge.
    for (unsigned i = 0; i <= 8 && interval * i < .94 * span; ++i) tick(interval * i);
    tick(span);
    const char* labels[] = {"−1", "−0.5", "0", "+0.5", "+1"};
    for (int i = -2; i <= 2; ++i) {
        const double y = amplitude(i * .5);
        label(svg, left - 15, y + 5, labels[i + 2], "end", 16, muted);
        line(svg, left, y, right, y, "#d3ebf7", i ? .18 : .5);
    }
    for (int i = 0; i <= 2; ++i) {
        const double y = level(i * .5);
        label(svg, left - 15, y + 5, i == 0 ? "0" : i == 1 ? "0.5" : "1", "end", 16, muted);
        line(svg, left, y, right, y, "#d3ebf7", .18);
    }
    label(svg, (left + right) / 2, 723, std::string("Time from selection start (") + unit + ")",
          "middle", 18, ink, true);
}

void curves(std::ostream& svg, const std::vector<EnvelopeBin>& bins, std::uint64_t count) {
    // Use each bucket's true time span. A polygon through bucket centers
    // would interpolate levels across abrupt boundaries and omit both ends.
    svg << std::fixed << std::setprecision(3)
        << "<path id=\"extrema\" fill=\"#4ccebe\" stroke=\"#4ccebe\" stroke-width=\"0.8\" d=\"M"
        << left << ' ' << amplitude(bins.front().maximum);
    for (const auto& bin : bins) {
        svg << 'V' << amplitude(bin.maximum) << 'H' << x_at(bin.end, count);
    }
    for (auto it = bins.rbegin(); it != bins.rend(); ++it) {
        svg << 'V' << amplitude(it->minimum) << 'H' << x_at(it->start, count);
    }
    svg << "Z\"/>\n"
        << "<path id=\"dc\" fill=\"none\" stroke=\"#ffca7a\" stroke-width=\"1.7\" d=\"M"
        << left << ' ' << amplitude(bins.front().dc_offset);
    for (const auto& bin : bins) {
        svg << 'V' << amplitude(bin.dc_offset) << 'H' << x_at(bin.end, count);
    }
    svg << "\"/>\n"
        << "<path id=\"rms\" fill=\"#88c9ff\" stroke=\"#88c9ff\" stroke-width=\"0.8\" d=\"M"
        << left << ' ' << rms_base;
    for (const auto& bin : bins) {
        svg << 'V' << level(bin.rms) << 'H' << x_at(bin.end, count);
    }
    svg << 'V' << rms_base << "Z\"/>\n";
}

}  // namespace

void write_waveform(Output* file, const Options& opts, const WaveInfo& wave, const Selection& region,
                    const std::vector<EnvelopeBin>& bins, Annotations strips) {
    if (bins.empty()) throw std::logic_error("empty waveform");
    const auto name = wave.channels == 1 && opts.channel.mode == ChannelMode::mix
        ? std::string("mono") : "channel " + opts.signal_label();
    std::ostringstream svg;
    const auto canvas = 760u + annotation_height(opts);
    svg << R"(<svg xmlns="http://www.w3.org/2000/svg" width="1440" height=")" << canvas << R"(" viewBox="0 0 1440 )" << canvas << R"(" role="img" aria-labelledby="title description">
<title id="title">Waveform and RMS levels</title>
<desc id="description">Signed minimum and maximum in green, mean in gold. The lower panel shows root mean square in blue. Time increases to the right. )"
        << name << ", samples [" << region.start << ", " << region.start + region.samples
        << ").</desc>\n<rect width=\"1440\" height=\"" << canvas << "\" fill=\"#f6f8fa\"/>\n"
        << "<g font-family=\"DejaVu Sans, sans-serif\">\n";
    label(svg, left, 53, "Waveform", "start", 32, ink, true);
    label(svg, right, 50, "SWEEPGLASS", "end", 17, drawing::accent, true);
    const auto settings = std::to_string(wave.rate) + " Hz   /   " + wave.precision() + "   /   " + name;
    label(svg, left, 88, settings, "start", 18, muted);
    const auto range = "Samples [" + std::to_string(region.start) + ", "
                     + std::to_string(region.start + region.samples) + ")   /   "
                     + std::to_string(bins.size()) + (bins.size() == 1 ? " column" : " columns");
    label(svg, right, 88, range, "end", 17, muted);
    label(svg, left, top - 15, "Signed amplitude", "start", 16, ink, true);
    svg << "<rect x=\"948\" y=\"122\" width=\"24\" height=\"13\" rx=\"2\" fill=\"#27b5a5\"/>\n"
           "<path d=\"M1185 129h24\" stroke=\"#dc8d1e\" stroke-width=\"4\"/>\n";
    label(svg, 981, top - 15, "Minimum to maximum", "start", 16, muted);
    label(svg, right, top - 15, "Mean", "end", 16, muted);
    label(svg, left, rms_top - 15, "RMS amplitude", "start", 16, ink, true);
    label(svg, right, rms_top - 15, "Includes DC", "end", 16, muted);
    axes(svg, region.samples, wave.rate);
    curves(svg, bins, region.samples);
    draw_annotations(svg, strips, opts, wave, region, EventAxis::samples);
    svg << "</g>\n</svg>\n";
    file->write(svg.str());
}

}  // namespace sweepglass
