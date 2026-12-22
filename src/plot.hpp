#pragma once

#include "options.hpp"
#include "bands.hpp"
#include "envelope.hpp"
#include "marks.hpp"
#include "mel.hpp"
#include "error_strip.hpp"
#include "onset_strip.hpp"
#include "output.hpp"
#include "overlay.hpp"
#include "selection.hpp"
#include "wav.hpp"

#include <cstdint>
#include <iosfwd>

namespace sweepglass {

// One deflate pass can feed both a raw PNG and a self-contained SVG image.
// Base64 data may arrive in arbitrary pieces, including one-byte writes.
class PngSink {
public:
    PngSink(Output* raw, Output* plot) : raw_(raw), plot_(plot) {}
    void write(const void* data, std::size_t size);
    void finish();
private:
    Output* raw_;
    Output* plot_;
    std::uint32_t pending_ = 0;
    unsigned bits_ = 0;
};

enum class EventAxis { frames, samples };
inline constexpr unsigned strip_height = 72;
inline unsigned annotation_height(const Options& opts) {
    return (opts.mark_events ? strip_height : 0) + (opts.mark_onsets ? strip_height : 0) +
           (opts.mark_errors ? strip_height : 0) + (opts.mark_cues ? strip_height : 0);
}
struct Annotations {
    const EventStrip* events;
    const OnsetStrip* onsets;
    const ErrorStrip* errors;
};
void draw_annotations(std::ostream& svg, Annotations strips, const Options& opts,
                      const WaveInfo& wave, const Selection& region, EventAxis axis);
void write_band_plot(Output* file, const Options& opts, const WaveInfo& wave,
                     const Selection& region, const OctaveBands& bands);
void write_waveform(Output* file, const Options& opts, const WaveInfo& wave, const Selection& region,
                    const std::vector<EnvelopeBin>& bins, Annotations strips);
struct PlotLabels {
    const std::vector<MelBand>* mel = nullptr;
    bool chroma = false;
};
void begin_plot(Output* file, const Options& opts, const WaveInfo& wave, const Selection& region,
                const FrequencyAxis& axis, PlotLabels labels = {});
void end_plot(Output* file, const Options& opts, const WaveInfo& wave, const Selection& region,
              const FrequencyAxis& axis, const std::vector<Trace>& traces,
              Annotations strips, PlotLabels labels = {});

}  // namespace sweepglass
