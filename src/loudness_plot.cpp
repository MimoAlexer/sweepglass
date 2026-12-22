#include "loudness_plot.hpp"
#include "drawing.hpp"

#include <algorithm>
#include <cmath>
#include <iomanip>
#include <limits>
#include <sstream>

namespace sweepglass {
namespace {

using drawing::ink;
using drawing::label;
using drawing::line;
using drawing::muted;
constexpr double left = 125, right = 1277, top = 210, bottom = 560;
constexpr char momentary[] = "#4bdbcc";
constexpr char short_term[] = "#ffca7a";
constexpr char integrated[] = "#ffffff";
constexpr char gate[] = "#b9afff";

struct Scale {
    int low = -70, high = 0;
    bool clipped = false;
    double y(double value) const {
        return bottom - (bottom - top) * (std::max<double>(low, value) - low) / (high - low);
    }
};

Scale choose_scale(const std::vector<LoudnessPoint>& m, const std::vector<LoudnessPoint>& s,
                   const LoudnessStats& stats) {
    if (m.empty() && s.empty()) return {};
    double lo = std::numeric_limits<double>::infinity(), hi = -lo;
    for (const auto* points : {&m, &s}) {
        for (const auto& point : *points) {
            lo = std::min(lo, point.lufs);
            hi = std::max(hi, point.lufs);
        }
    }
    Scale scale;
    scale.high = 5 * static_cast<int>(std::ceil((hi + 2) / 5));
    // The final traces of a filter ringing into silence can reach -240 LUFS.
    // Reserve visible space for useful detail and always include both rules.
    scale.low = std::clamp(5 * static_cast<int>(std::floor((lo - 2) / 5)),
                           scale.high - 90, scale.high - 30);
    if (stats.effective_gate_lufs) {
        scale.low = std::min(scale.low, 5 * static_cast<int>(std::floor((*stats.effective_gate_lufs - 2) / 5)));
    }
    scale.clipped = lo < scale.low;
    return scale;
}

std::string reading(const std::optional<double>& level) {
    if (!level) return "—";
    std::ostringstream value;
    value << std::fixed << std::setprecision(2) << *level << " LUFS";
    return value.str();
}

void metric(std::ostream& svg, double x, const char* name, const std::optional<double>& level,
            const char* color, const char* dash = "") {
    svg << "<rect x=\"" << x << "\" y=\"116\" width=\"52\" height=\"22\" rx=\"5\" fill=\"#102738\"/>\n"
        << "<path d=\"M" << x + 7 << " 127h38\" stroke=\"" << color << "\" stroke-width=\"3\"";
    if (*dash) svg << " stroke-dasharray=\"" << dash << "\"";
    svg << "/>\n";
    label(svg, x + 64, 133, name, "start", 17, muted);
    label(svg, x, 174, reading(level), "start", 26, ink, true);
}

void axes(std::ostream& svg, const Scale& scale, double duration) {
    svg << "<rect x=\"125\" y=\"210\" width=\"1152\" height=\"350\" fill=\"#102738\"/>\n";
    const int step = scale.high - scale.low <= 40 ? 5 : 10;
    for (int db = scale.high; db >= scale.low; db -= step) {
        const auto y = scale.y(db);
        label(svg, left - 16, y + 5, std::to_string(db), "end", 16, muted);
        line(svg, left, y, right, y, "#d3ebf7", .18);
    }
    if ((scale.high - scale.low) % step) {
        label(svg, left - 16, bottom + 5, std::to_string(scale.low), "end", 16, muted);
    }

    // Use elapsed time to retain readable labels on late RF64 selections.
    const auto factor = duration >= 1 ? 1. : duration >= .001 ? 1000. : 1000000.;
    const char* unit = factor == 1 ? "s" : factor == 1000 ? "ms" : "µs";
    const double span = factor * duration;
    const auto base = std::pow(10., std::floor(std::log10(span / 8)));
    double interval = base;
    for (const auto mult : {1., 2., 2.5, 5., 10.}) {
        interval = base * mult;
        if (interval >= span / 8) break;
    }
    const auto tick = [&](double value) {
        const double x = left + (right - left) * value / span;
        std::ostringstream number;
        number << std::setprecision(6) << value;
        line(svg, x, top, x, bottom, "#d3ebf7", .13);
        line(svg, x, bottom, x, bottom + 7, muted);
        label(svg, x, bottom + 32, number.str(), "middle", 16, muted);
    };
    for (int i = 0; i <= 8 && i * interval < .91 * span; ++i) tick(i * interval);
    tick(span);
    label(svg, (left + right) / 2, 632, std::string("Time from selection start (") + unit + ")",
          "middle", 18, ink, true);
    label(svg, left - 14, top - 23, "LUFS", "end", 14, muted, true);
}

void rule(std::ostream& svg, const Scale& scale, const char* id, const std::optional<double>& level,
          const char* color, const char* dash) {
    if (!level) return;
    svg << "<path id=\"" << id << "\" stroke=\"" << color << "\" stroke-width=\"1.9\""
        << " stroke-dasharray=\"" << dash << "\" d=\"M" << left << ' ' << scale.y(*level)
        << "H" << right << "\"/>\n";
}

void curve(std::ostream& svg, const Scale& scale, const char* id, const char* color,
           const std::vector<LoudnessPoint>& points, std::uint64_t samples, double stroke) {
    if (points.empty()) return;
    const auto x = [&](std::uint64_t end) {
        return left + (right - left) * static_cast<double>(end) / static_cast<double>(samples);
    };
    svg << "<path id=\"" << id << "\" fill=\"none\" stroke=\"" << color
        << "\" stroke-width=\"" << stroke << "\" stroke-linejoin=\"round\" stroke-linecap=\"round\" d=\"";
    std::uint64_t run = 0;
    for (const auto& p : points) {
        svg << (p.run == run ? 'L' : 'M') << x(p.end) << ' ' << scale.y(p.lufs);
        run = p.run;
    }
    svg << "\"/>\n";
    // SVG move-to commands alone do not ink isolated readings.
    for (std::size_t i = 0; i < points.size(); ++i) {
        const auto& p = points[i];
        if ((i == 0 || points[i - 1].run != p.run) &&
            (i + 1 == points.size() || points[i + 1].run != p.run)) {
            svg << "<circle cx=\"" << x(p.end) << "\" cy=\"" << scale.y(p.lufs)
                << "\" r=\"3.5\" fill=\"" << color << "\"/>\n";
        }
    }
}

}  // namespace

void write_loudness_plot(Output& file, const LoudnessTrace& trace, const LoudnessStats& stats,
                         std::uint64_t start, std::uint64_t samples, unsigned rate,
                         const std::string& signal) {
    const auto m = trace.momentary();
    const auto s = trace.short_term();
    const auto scale = choose_scale(m, s, stats);
    std::ostringstream svg;
    svg << R"(<svg xmlns="http://www.w3.org/2000/svg" width="1440" height="720" viewBox="0 0 1440 720" role="img" aria-labelledby="title description">
<title id="title">Loudness over time</title>
<desc id="description">Elapsed time increases to the right. The 400 ms level is green and the three-second level is gold. )"
        << "Integrated level " << reading(stats.integrated_lufs) << ". Gate " << reading(stats.effective_gate_lufs)
        << ". " << signal << ", samples [" << start << ", " << start + samples << ").</desc>\n"
        << "<rect width=\"1440\" height=\"720\" fill=\"#f6f8fa\"/>\n"
        << "<g font-family=\"DejaVu Sans, sans-serif\">\n";
    label(svg, left, 53, "Loudness over time", "start", 32, ink, true);
    label(svg, right, 50, "SWEEPGLASS", "end", 17, drawing::accent, true);
    label(svg, left, 86, std::to_string(rate) + " Hz   /   " + signal + "   /   K-weighted", "start", 18, muted);
    label(svg, right, 86, "Samples [" + std::to_string(start) + ", " + std::to_string(start + samples) + ")",
          "end", 17, muted);
    metric(svg, left, "400 ms maximum", stats.max_momentary_lufs, momentary);
    metric(svg, 425, "3 s maximum", stats.max_short_term_lufs, short_term);
    metric(svg, 726, "Integrated", stats.integrated_lufs, integrated, "10 5");
    metric(svg, 1025, "Integration gate", stats.effective_gate_lufs, gate, "3 4");
    svg << "<g id=\"levels\" data-floor-lufs=\"" << scale.low << "\" data-ceiling-lufs=\""
        << scale.high << "\">\n";
    axes(svg, scale, static_cast<double>(samples) / rate);
    svg << std::fixed << std::setprecision(3);
    rule(svg, scale, "gate", stats.effective_gate_lufs, gate, "3 4");
    rule(svg, scale, "integrated", stats.integrated_lufs, integrated, "10 5");
    curve(svg, scale, "momentary", momentary, m, samples, 2.3);
    curve(svg, scale, "short-term", short_term, s, samples, 3.1);
    if (m.empty() && s.empty()) {
        svg << "<text id=\"empty\" x=\"701\" y=\"392\" text-anchor=\"middle\" fill=\"#f6f8fa\" font-size=\"23\">"
            << (samples * 5 < rate * 2 ? "No complete 400 ms window" : "No measurable level") << "</text>\n";
    }
    svg << "</g>\n";
    label(svg, left, 679, "Readings are placed at the end of each window. Gaps indicate missing levels.",
          "start", 16, muted);
    if (scale.clipped) {
        label(svg, right, 679, "Levels below " + std::to_string(scale.low) + " LUFS sit on the lower edge.",
              "end", 16, muted);
    }
    svg << "</g>\n</svg>\n";
    file.write(svg.str());
}

}  // namespace sweepglass
