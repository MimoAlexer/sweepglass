#include "plot.hpp"
#include "drawing.hpp"
#include "chroma.hpp"
#include "geometry.hpp"
#include "numeric.hpp"

#include <algorithm>
#include <array>
#include <cmath>
#include <iomanip>
#include <sstream>
#include <string>

namespace sweepglass {
namespace {

constexpr char alphabet[] = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
constexpr double x0 = 125, y0 = 150, width = 1152, height = 552;
constexpr double right = x0 + width, bottom = y0 + height;

std::string decimal(double value, double step) {
    if (value == 0) return "0";
    if (value < 0 && -value < 0.001) {
        // Avoid turning the whole legend into "-0" at very narrow dB ranges.
        std::ostringstream tiny;
        tiny << std::scientific << std::setprecision(1) << value;
        return tiny.str();
    }
    const int digits = std::clamp(3 - static_cast<int>(std::floor(std::log10(step))), 3, 12);
    std::ostringstream s;
    s << std::fixed << std::setprecision(digits) << value;
    auto text = s.str();
    text.erase(text.find_last_not_of('0') + 1);
    if (text.back() == '.') text.pop_back();
    return text;
}

// Mel filter centers need no more than seven significant digits to
// distinguish adjacent ticks, even when a crop spans only two upper bins.
std::vector<std::string> mel_tick_labels(const std::vector<unsigned>& ticks,
                                         const std::vector<MelBand>& filters) {
    std::vector<std::string> labels;
    for (int digits = 5; digits <= 7; ++digits) {
        labels.clear();
        bool distinct = true;
        for (const auto k : ticks) {
            std::ostringstream text;
            text << std::setprecision(digits) << filters.at(k).center_hz;
            if (!labels.empty() && labels.back() == text.str()) distinct = false;
            labels.push_back(text.str());
        }
        if (distinct) break;
    }
    return labels;
}

using drawing::label;
using drawing::line;
using drawing::ink;
using drawing::muted;
using drawing::accent;

template<typename F>
void ticks(std::uint64_t count, unsigned intervals, F visit) {
    // Tick marks identify actual frame or bin centers. One cell has one tick.
    const auto n = static_cast<unsigned>(std::min<std::uint64_t>(count - 1, intervals));
    for (unsigned i = 0; i <= n; ++i) {
        const auto index = tick_index(count - 1, i, n);
        const double position = (static_cast<double>(index) + 0.5) / static_cast<double>(count);
        visit(index, position);
    }
}

// Plot-space geometry follows the full analysis grid even when the PNG is pooled.
void draw_tracks(std::ostream& svg, const FrequencyAxis& axis, std::uint64_t frames,
                 const std::vector<Trace>& traces) {
    static constexpr std::array<const char*, TrackOverlay::max_traces> colors{
        "#ff9d62", "#53e1ff", "#ef98fa", "#92ff86", "#fff275", "#c2b1ff"
    };
    static_assert(TrackOverlay::columns == static_cast<unsigned>(width));
    if (traces.empty()) {
        label(svg, x0, 812, "No tracks with three visible observations", "start", 16, muted);
        return;
    }
    const auto project_x = [frames](std::uint64_t frame) {
        return x0 + width * (static_cast<double>(frame) + 0.5) / static_cast<double>(frames);
    };
    const auto project_y = [&axis](double bin) { return bottom - height * axis.position(bin); };

    svg << std::fixed << std::setprecision(7)
        << "<defs><clipPath id=\"track-clip\"><rect x=\"" << x0 << "\" y=\"" << y0
        << "\" width=\"" << width << "\" height=\"" << height << "\"/></clipPath>\n";
    for (const auto& trace : traces) {
        svg << "<g id=\"trace-" << trace.id << "\"><path data-track-id=\"" << trace.id
            << "\" data-hits=\"" << trace.hits << "\" d=\"";
        for (const auto& p : trace.points) {
            svg << (p.move ? "M" : "L") << project_x(p.frame) << ' ' << project_y(p.bin) << ' ';
        }
        svg << "\"/>\n";
        // A lone "move to" would be invisible. A round zero-length line marks
        // an isolated retained observation without implying another sample.
        for (std::size_t i = 0; i < trace.points.size(); ++i) {
            const auto& p = trace.points[i];
            if (!p.move || (i + 1 < trace.points.size() && !trace.points[i + 1].move)) continue;
            svg << "<path d=\"M" << project_x(p.frame) << ' ' << project_y(p.bin) << " l0 0\"/>\n";
        }
        svg << "</g>\n";
    }
    svg << "</defs>\n<g clip-path=\"url(#track-clip)\" fill=\"none\" "
           "stroke-linecap=\"round\" stroke-linejoin=\"round\">\n";
    for (std::size_t i = traces.size(); i-- > 0;) {
        const auto& trace = traces[i];
        svg << "<g><title>Track " << trace.id << ", " << trace.hits << " measurements</title>\n"
            << "<use xlink:href=\"#trace-" << trace.id << "\" stroke=\"#071222\" stroke-width=\"5\"/>\n"
            << "<use xlink:href=\"#trace-" << trace.id << "\" stroke=\"" << colors[i]
            << "\" stroke-width=\"2.6\"/></g>\n";
    }
    svg << "</g>\n";
    label(svg, x0, 814, "Track ID", "start", 16, ink, true);
    for (std::size_t i = 0; i < traces.size(); ++i) {
        const auto x = x0 + 106 + 174 * static_cast<double>(i);
        svg << "<g stroke-linecap=\"round\"><path d=\"M" << x << " 808 h26\" stroke=\"#071222\" "
            << "stroke-width=\"7\"/><path d=\"M" << x << " 808 h26\" stroke=\"" << colors[i]
            << "\" stroke-width=\"3\"/></g>\n";
        label(svg, x + 40, 814, std::to_string(traces[i].id), "start", 16, ink);
    }
}

}  // namespace

void PngSink::write(const void* data, std::size_t size) {
    if (raw_) raw_->write(data, size);
    if (!plot_ || !size) return;
    const auto* bytes = static_cast<const unsigned char*>(data);
    std::array<char, 4096> block;
    std::size_t used = 0;
    for (std::size_t i = 0; i < size; ++i) {
        pending_ = (pending_ << 8) | bytes[i];
        bits_ += 8;
        while (bits_ >= 6) {
            bits_ -= 6;
            block[used++] = alphabet[(pending_ >> bits_) & 63u];
            if (used == block.size()) {
                plot_->write(block.data(), used);
                used = 0;
            }
        }
    }
    plot_->write(block.data(), used);
}

void PngSink::finish() {
    if (plot_ && bits_) {
        const char tail[] = {alphabet[(pending_ << (6 - bits_)) & 63u], '=', '='};
        plot_->write(tail, bits_ == 2 ? 3 : 2);
        bits_ = 0;
    }
}

void begin_plot(Output* file, const Options& opts, const WaveInfo& wave, const Selection& region,
                const FrequencyAxis& axis, PlotLabels scale) {
    const bool mel = scale.mel != nullptr;
    std::ostringstream svg;
    const auto canvas = 840u + annotation_height(opts);
    const auto title = scale.chroma ? "Chromagram" : mel ? "Mel spectrogram" : opts.reassign_image
                       ? "Reassigned Hann spectrogram" : "Hann spectrogram";
    const LevelScale levels(opts.display_floor(), opts.ceiling_db);
    svg << R"(<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" width="1440" height=")" << canvas << R"(" viewBox="0 0 1440 )" << canvas << R"(" role="img" aria-labelledby="title description">
<title id="title">)" << title << R"(</title>
<desc id="description">)" << (scale.chroma ? "Pitch class RMS in dBFS. " :
                                 mel ? "Mel band RMS in dBFS. " : "One-sided amplitude in dBFS. ")
        << "Time increases to the right. "
        << (scale.chroma ? "C is at the bottom and B is at the top. " : "Frequency increases upward. ")
        << region.frames << " frames and " << axis.bins()
        << (scale.chroma ? " pitch classes.</desc>\n" : mel ? " Mel filters.</desc>\n" : " frequency bins.</desc>\n")
        << "<defs><linearGradient id=\"levels\" data-floor-db=\"" << number(opts.display_floor())
        << "\" data-ceiling-db=\"" << number(opts.ceiling_db) << "\" x1=\"0\" y1=\"1\" x2=\"0\" y2=\"0\">\n";
    for (std::size_t i = 0; i < palette_stops.size(); ++i) {
        const auto& c = palette_stops[i];
        svg << "<stop offset=\"" << static_cast<double>(i) / (palette_stops.size() - 1)
            << "\" stop-color=\"rgb(" << +c[0] << ',' << +c[1] << ',' << +c[2] << ")\"/>\n";
    }
    svg << "</linearGradient></defs>\n"
        << "<rect width=\"1440\" height=\"" << canvas << "\" fill=\"#f6f8fa\"/>\n"
        << "<g font-family=\"DejaVu Sans, sans-serif\">\n";
    label(svg, x0, 53, title, "start", 32, ink, true);
    const auto channel = wave.channels == 1 && opts.channel.mode == ChannelMode::mix
        ? std::string("mono") : "channel " + opts.signal_label();
    std::ostringstream settings;
    settings << wave.rate << " Hz   /   " << wave.precision() << "   /   " << channel
             << "   /   FFT " << opts.fft;
    if (opts.window != opts.fft) settings << "   /   Window " << opts.window;
    settings << "   /   Hop " << opts.hop << " samples";
    label(svg, x0, 88, settings.str(), "start", 18, muted);
    label(svg, right, 50, "SWEEPGLASS", "end", 17, accent, true);
    const auto counts = std::to_string(region.frames) + (region.frames == 1 ? " frame" : " frames")
                      + "  ×  " + std::to_string(axis.bins()) + (scale.chroma ? " classes" : mel ? (axis.bins() == 1 ? " band" : " bands")
                                                                    : (axis.bins() == 1 ? " bin" : " bins"));
    label(svg, right, 88, counts, "end", 18, muted);
    const std::string axis_title = scale.chroma ? "Pitch class   /   RMS   /   A4 = " + number(opts.a4_hz) + " Hz"
                          : mel ? "Mel filter center (Hz)   /   RMS"
                          : opts.log_frequency ? "Frequency (Hz)  /  logarithmic" : "Frequency (Hz)";
    label(svg, x0, y0 - 15, axis_title, "start", 16, ink, true);
    if (levels.relative()) {
        label(svg, right, y0 - 15, "Levels in dB relative to " + number(opts.ceiling_db) + " dBFS",
              "end", 16, muted);
    }
    label(svg, 1315, y0 - 15, levels.relative() ? "dB" : "dBFS", "start", 16, ink, true);
    svg << "<image x=\"" << x0 << "\" y=\"" << y0 << "\" width=\"" << width
        << "\" height=\"" << height << "\" preserveAspectRatio=\"none\" "
        << (scale.chroma ? "image-rendering=\"optimizeSpeed\" style=\"image-rendering:pixelated\" " : "")
        << "xlink:href=\"data:image/png;base64,";
    file->write(svg.str());
}

void end_plot(Output* file, const Options& opts, const WaveInfo& wave, const Selection& region,
              const FrequencyAxis& axis, const std::vector<Trace>& traces,
              Annotations strips, PlotLabels scale) {
    const auto* mel = scale.mel;
    std::ostringstream svg;
    svg << "\"/>\n" << std::setprecision(9);
    const double bin_hz = static_cast<double>(wave.rate) / opts.fft;
    const double hop_s = static_cast<double>(opts.hop) / wave.rate;
    ticks(region.frames, 6, [&](std::uint64_t j, double fraction) {
        const double x = x0 + fraction * width;
        const double time = static_cast<double>(region.start + j * opts.hop + opts.window / 2) / wave.rate;
        line(svg, x, y0, x, bottom, "#e0eeff", 0.13);
        line(svg, x, bottom, x, bottom + 7, muted);
        label(svg, x, bottom + 32, decimal(time, hop_s), "middle", 16, muted);
    });
    if (scale.chroma) {
        // One band per pitch class. Center each name in its own raster row.
        constexpr double step = height / 12;
        for (unsigned k = 0; k < pitch_classes.size(); ++k) {
            const double edge = bottom - k * step;
            const double y = edge - step / 2;
            svg << "<g data-class=\"" << k << "\">\n";
            if (k) line(svg, x0, edge, right, edge, "#e0eeff", 0.20);
            line(svg, x0 - 7, y, x0, y, muted);
            label(svg, x0 - 15, y + 5, pitch_classes[k], "end", 16, ink, true);
            svg << "</g>\n";
        }
    } else {
        const auto frequencies = axis.ticks();
        const auto labels = mel ? mel_tick_labels(frequencies, *mel) : std::vector<std::string>{};
        for (std::size_t i = 0; i < frequencies.size(); ++i) {
            const auto k = frequencies[i];
            const double y = bottom - axis.position(k) * height;
            if (mel) {
                svg << "<g data-band=\"" << k << "\" data-center-hz=\""
                    << number(mel->at(k).center_hz) << "\">\n";
            }
            line(svg, x0, y, right, y, "#e0eeff", 0.13);
            line(svg, x0 - 7, y, x0, y, muted);
            label(svg, x0 - 15, y + 5, mel ? labels[i] : decimal(k * bin_hz, bin_hz), "end", 15, muted);
            if (mel) svg << "</g>\n";
        }
    }
    label(svg, x0 + width / 2, bottom + 73, "Time (s)", "middle", 18, ink, true);
    svg << "<rect x=\"1315\" y=\"" << y0 << "\" width=\"18\" height=\"" << height
        << "\" fill=\"url(#levels)\"/>\n";
    const LevelScale levels(opts.display_floor(), opts.ceiling_db);
    for (unsigned i = 0; i <= 6; ++i) {
        const double y = y0 + height * i / 6;
        line(svg, 1333, y, 1340, y, muted);
        label(svg, 1347, y + 5, levels.label(i), "start", 15, muted);
    }
    if (opts.overlay_tracks && !mel && !scale.chroma) draw_tracks(svg, axis, region.frames, traces);
    draw_annotations(svg, strips, opts, wave, region, EventAxis::frames);
    svg << "</g>\n</svg>\n";
    file->write(svg.str());
}

}  // namespace sweepglass
