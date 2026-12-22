#include "plot.hpp"
#include "drawing.hpp"
#include "cue_strip.hpp"
#include "numeric.hpp"

#include <algorithm>
#include <iomanip>
#include <string>

namespace sweepglass {
namespace {

void draw_events(std::ostream& svg, const EventStrip& marks, const Options& opts,
                 const WaveInfo& wave, const Selection& region, EventAxis axis) {
    const auto& groups = marks.groups();
    const auto count = groups.empty() ? 0 : groups.back().last_id;
    const bool frames = axis == EventAxis::frames;
    const auto extent = frames ? region.frames : region.samples;
    const unsigned y = frames ? 840 : 760;
    const auto units = frames ? "frames" : "samples";
    constexpr double left = 125, width = EventStrip::width;
    const auto at = [extent](std::uint64_t i) {
        return left + width * (static_cast<double>(i) / static_cast<double>(extent));
    };
    const double df = static_cast<double>(wave.rate) / opts.fft;
    const auto band = number(region.first_bin * df) + "–" + number(region.last_bin * df) + " Hz";
    const auto title = std::to_string(count) + (count == 1 ? " event" : " events");
    svg << std::fixed << std::setprecision(4)
        << "<g id=\"events\" data-count=\"" << count << "\" data-axis=\"" << units
        << "\" data-extent=\"" << extent << "\">\n"
        << "<title>" << title << ", " << band << " above or at " << number(opts.event_db)
        << " dBFS</title>\n";
    drawing::label(svg, left, y, title, "start", 17, drawing::ink, true);
    drawing::label(svg, left + width, y, band + "    /    Threshold " + number(opts.event_db) + " dBFS",
                   "end", 16, drawing::muted);
    svg << "<path fill=\"#dce6ec\" d=\"M125 " << y + 14 << "h1152v32H125Z\"/>\n";
    for (const auto& mark : groups) {
        // Preserve the original numbers in metadata even if the mark is
        // smaller than a pixel, or multiple events share a visual group.
        const double start = at(mark.start), end = at(mark.end);
        const double span = std::max(1.0, end - start);
        const double x = std::clamp((start + end - span) * .5, left, left + width - span);
        const bool single = mark.first_id == mark.last_id;
        const auto ids = std::to_string(mark.first_id) + (single ? "" : "–" + std::to_string(mark.last_id));
        svg << "<rect data-first-id=\"" << mark.first_id << "\" data-last-id=\"" << mark.last_id
            << "\" data-start=\"" << mark.start << "\" data-end=\"" << mark.end
            << "\" x=\"" << x << "\" y=\"" << y + 14 << "\" width=\"" << span
            << "\" height=\"32\" rx=\"" << std::min(4.0, span / 5.0) << "\" fill=\""
            << (single ? "#07685e" : "#584884") << "\"><title>"
            << (single ? "Event " : "Events ") << ids << "</title></rect>\n";
        if (span > 16 + 11 * static_cast<double>(ids.size())) {
            drawing::label(svg, x + span / 2, y + 36, ids, "middle", 16, "#ffffff", true);
        }
    }
    svg << "</g>\n";
}

void draw_cues(std::ostream& svg, const Options& opts, const WaveInfo& wave,
               const Selection& region, EventAxis axis) {
    const bool plot = axis == EventAxis::frames;
    const bool centers = plot && region.frames > 1;
    const CueStrip strip(wave.cues, region.start, region.samples, region.frames,
                         opts.window, opts.hop, plot);
    const auto& groups = strip.groups();
    const auto count = wave.cues.count(region.start, region.start + region.samples);
    const auto y = (plot ? 840u : 760u) + annotation_height(opts) - strip_height;
    constexpr double left = 125, width = 1152;
    const auto x_at = [](const CueGroup& group) { return left + width * group.fraction; };
    unsigned outside = 0;
    for (const auto& group : groups) outside += group.before + group.after;
    auto description = std::string(centers ? "Frame centers" : "Sample timeline");
    if (outside) description += "    /    " + std::to_string(outside) + " at image edges";
    if (groups.size() < count) description += "    /    Nearby cues grouped";
    const auto title = std::to_string(count) + (count == 1 ? " WAV cue" : " WAV cues");
    svg << std::fixed << std::setprecision(4) << "<g id=\"cues\" data-count=\"" << count
        << "\" data-axis=\"" << (centers ? "frames" : "samples")
        << "\" data-start-sample=\"" << region.start << "\" data-end-sample=\""
        << region.start + region.samples << "\">\n<title>" << title << ", " << description << "</title>\n";
    drawing::label(svg, left, y, title, "start", 17, drawing::ink, true);
    drawing::label(svg, left + width, y, description, "end", 16, drawing::muted);
    svg << "<path fill=\"#dce6ec\" d=\"M125 " << y + 14 << "h1152v32H125Z\"/>\n";
    double occupied = left;
    for (std::size_t i = 0; i < groups.size(); ++i) {
        const auto& group = groups[i];
        const bool single = group.count == 1;
        const char* color = single ? "#184e80" : "#584884";
        auto text = "#" + std::to_string(group.first_id);
        if (group.count == 2) text += " + #" + std::to_string(group.last_id);
        if (group.count > 2) text = std::to_string(group.count) + " cues";
        const auto x = x_at(group);
        const auto next = i + 1 < groups.size() ? x_at(groups[i + 1]) : left + width;
        svg << "<g class=\"cue\" data-count=\"" << group.count << "\" data-first-id=\""
            << group.first_id << "\" data-last-id=\"" << group.last_id
            << "\" data-first-sample=\"" << group.first_sample << "\" data-last-sample=\""
            << group.last_sample << "\" data-before=\"" << group.before << "\" data-after=\""
            << group.after << "\">\n<title>Cue " << group.first_id << " at sample " << group.first_sample;
        if (!single) {
            svg << ", " << group.count << " points ending with cue " << group.last_id
                << " at sample " << group.last_sample;
        }
        if (group.before) svg << ", " << group.before << " before image";
        if (group.after) svg << ", " << group.after << " after image";
        svg << "</title>\n<line x1=\"" << x << "\" x2=\"" << x << "\" y1=\"" << y + 14
            << "\" y2=\"" << y + 46 << "\" stroke=\"" << color << "\" stroke-width=\"2.5\"/>\n";
        const auto space = 18 + 12 * static_cast<double>(text.size());
        // Try the other side when the marker is against the right margin.
        if (next - x >= space) {
            drawing::label(svg, x + 8, y + 36, text, "start", 16, color, true);
            occupied = x + space;
        } else {
            if (x - occupied >= space) drawing::label(svg, x - 8, y + 36, text, "end", 16, color, true);
            occupied = x;
        }
        svg << "</g>\n";
    }
    svg << "</g>\n";
}

void draw_onsets(std::ostream& svg, const OnsetStrip& strip, const Options& opts,
                 const WaveInfo& wave, const Selection& region, EventAxis axis) {
    const auto& groups = strip.groups();
    const auto count = groups.empty() ? 0 : groups.back().last_id;
    const bool frames = axis == EventAxis::frames;
    const auto extent = frames ? region.frames : region.samples;
    const auto y = (frames ? 840u : 760u) + (opts.mark_events ? strip_height : 0);
    constexpr double left = 125, width = 1152;
    const auto x_at = [extent, frames](std::uint64_t i) {
        const double point = static_cast<double>(i) + (frames ? .5 : 0);
        return left + width * (point / static_cast<double>(extent));
    };
    const auto title = std::to_string(count) + (count == 1 ? " onset" : " onsets");
    const auto settings = "Rise threshold " + number(opts.onset_db) + " dBFS    /    Radius "
                        + std::to_string(opts.onset_radius) + (opts.onset_radius == 1 ? " frame" : " frames");
    const double df = static_cast<double>(wave.rate) / opts.fft;
    const auto band = number(region.first_bin * df) + "–" + number(region.last_bin * df) + " Hz";
    svg << std::fixed << std::setprecision(4) << "<g id=\"onsets\" data-count=\"" << count
        << "\" data-axis=\"" << (frames ? "frames" : "samples") << "\" data-extent=\"" << extent
        << "\">\n<title>" << title << ", " << band << ", " << settings << "</title>\n";
    drawing::label(svg, left, y, title, "start", 17, drawing::ink, true);
    drawing::label(svg, left + width, y, band + "    /    " + settings, "end", 16, drawing::muted);
    svg << "<path fill=\"#dce6ec\" d=\"M125 " << y + 14 << "h1152v32H125Z\"/>\n";
    for (std::size_t i = 0; i < groups.size(); ++i) {
        const auto& point = groups[i];
        const double x = x_at(point.peak);
        const auto next = i + 1 == groups.size() ? left + width : x_at(groups[i + 1].peak);
        const bool single = point.first_id == point.last_id;
        const auto ids = std::to_string(point.first_id)
                       + (single ? "" : "–" + std::to_string(point.last_id));
        const char* color = single ? "#9d4a0c" : "#584884";
        const auto hz = number(point.flux.rise_bin * df);
        svg << "<g class=\"onset\" data-first-id=\"" << point.first_id << "\" data-last-id=\""
            << point.last_id << "\" data-first=\"" << point.first << "\" data-last=\"" << point.last
            << "\" data-peak=\"" << point.peak << "\" data-rise=\"" << number(point.flux.rise)
            << "\" data-bin=\"" << point.flux.rise_bin << "\">\n<title>"
            << (single ? "Onset " : "Onsets ") << ids << ", strongest rise at " << hz << " Hz</title>\n"
            << "<line x1=\"" << x << "\" x2=\"" << x << "\" y1=\"" << y + 14 << "\" y2=\""
            << y + 46 << "\" stroke=\"" << color << "\" stroke-width=\"2.5\"/>\n";
        // Never round the point to a column center. Only its printed ID is
        // optional when adjacent detections leave too little space.
        if (next - x >= 18 + 11 * static_cast<double>(ids.size())) {
            drawing::label(svg, x + 8, y + 36, ids, "start", 16, color, true);
        }
        svg << "</g>\n";
    }
    svg << "</g>\n";
}

void draw_errors(std::ostream& svg, const ErrorStrip& errors, const Options& opts,
                 const Selection& region, EventAxis axis) {
    const auto& groups = errors.groups();
    const auto count = groups.empty() ? 0 : groups.back().last_id;
    const bool plot = axis == EventAxis::frames;
    const auto units = plot && region.frames > 1 ? "frames" : "samples";
    const auto y = (plot ? 840u : 760u) + (opts.mark_events ? strip_height : 0)
                                      + (opts.mark_onsets ? strip_height : 0);
    constexpr double left = 125, width = ErrorStrip::width;
    const auto title = std::to_string(count) + (count == 1 ? " difference range" : " difference ranges");
    auto detail = "Absolute error &gt; " + number(opts.tolerance()) + "    /    Gap "
                + std::to_string(opts.error_gap) + (opts.error_gap == 1 ? " sample" : " samples");
    if (groups.size() < count) detail += "    /    Nearby ranges grouped";
    if (!groups.empty() && (groups.front().before || groups.back().after)) detail += "    /    Clipped at edges";
    svg << std::fixed << std::setprecision(4)
        << "<g id=\"errors\" data-count=\"" << count << "\" data-axis=\"" << units
        << "\" data-start-sample=\"" << region.start << "\" data-end-sample=\""
        << region.start + region.samples << "\" data-reference-start=\""
        << opts.reference_start.value_or(region.start) << "\" data-limit=\"" << number(opts.tolerance())
        << "\" data-gap=\"" << opts.error_gap << "\">\n<title>" << title << ", " << detail << "</title>\n";
    drawing::label(svg, left, y, title, "start", 17, drawing::ink, true);
    drawing::label(svg, left + width, y, detail, "end", 16, drawing::muted);
    svg << "<path fill=\"#dce6ec\" d=\"M125 " << y + 14 << "h1152v32H125Z\"/>\n";
    for (std::size_t i = 0; i < groups.size(); ++i) {
        const auto& group = groups[i];
        const double start = left + width * group.left, end = left + width * group.right;
        const double span = std::max(1.0, end - start);
        const double x = std::clamp((start + end - span) * .5, left, left + width - span);
        const bool single = group.first_id == group.last_id;
        const auto ids = std::to_string(group.first_id) + (single ? "" : "–" + std::to_string(group.last_id));
        const auto begin_sample = region.start + group.first, end_sample = region.start + group.end;
        const auto color = single ? "#9c2551" : "#62377e";
        svg << "<rect data-first-id=\"" << group.first_id << "\" data-last-id=\"" << group.last_id
            << "\" data-start=\"" << begin_sample << "\" data-end=\"" << end_sample
            << "\" data-before=\"" << group.before << "\" data-after=\"" << group.after
            << "\" x=\"" << x << "\" y=\"" << y + 14 << "\" width=\"" << span
            << "\" height=\"32\" rx=\"" << std::min(4.0, span / 5.0) << "\" fill=\"" << color << "\"><title>"
            << (single ? "Difference " : "Differences ") << ids << ", input samples ["
            << begin_sample << ", " << end_sample << ")</title></rect>\n";
        const auto needed = 16 + 11 * static_cast<double>(ids.size());
        const double next = left + width * (i + 1 < groups.size() ? groups[i + 1].left : 1.0);
        if (span > needed) {
            drawing::label(svg, x + span / 2, y + 36, ids, "middle", 16, "#ffffff", true);
        } else if (next - (x + span) > needed) {
            drawing::label(svg, x + span + 7, y + 36, ids, "start", 16, color, true);
        }
    }
    svg << "</g>\n";
}

}  // namespace

void draw_annotations(std::ostream& svg, Annotations strips, const Options& opts,
                      const WaveInfo& wave, const Selection& region, EventAxis axis) {
    if (strips.events) draw_events(svg, *strips.events, opts, wave, region, axis);
    if (strips.onsets) draw_onsets(svg, *strips.onsets, opts, wave, region, axis);
    if (strips.errors) draw_errors(svg, *strips.errors, opts, region, axis);
    if (opts.mark_cues) draw_cues(svg, opts, wave, region, axis);
}

}  // namespace sweepglass
