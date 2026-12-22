#pragma once

#include "gain_plan.hpp"
#include "normalization.hpp"
#include "loudness.hpp"
#include "true_peak.hpp"
#include "loudness_plot.hpp"
#include "loudness_range.hpp"
#include "numeric.hpp"
#include "options.hpp"
#include "output.hpp"
#include "program_power.hpp"
#include "routing.hpp"
#include "selection.hpp"

#include <sstream>

namespace sweepglass {

class LoudnessWriter {
public:
    LoudnessWriter(OutputSet& outputs, const Options& opts, const Selection& region, unsigned rate, const Routing& routes)
        : report_(outputs.open(opts.loudness)), history_(outputs.open(opts.loudness_history)),
          plot_(outputs.open(opts.loudness_plot)),
          meter_(std::in_place, rate, region.samples, opts.integrating_loudness()),
          plan_(meter_->plan()), start_(region.start), samples_(region.samples),
          rate_(rate), channel_(opts.signal_label()) {
        target_ = opts.target_lufs;
        ceiling_ = opts.ceiling_dbtp;
        if (target_ && routes.loudness_weights.empty()) signal_peak_.emplace();
        if (plot_) {
            trace_.emplace(rows(), opts.columns);
            plot_label_ = channel_;
            if (opts.loudness_mode == "pair") {
                plot_label_ = opts.pair ? "pair " + opts.pair->label() : "stereo pair";
            } else if (opts.loudness_mode == "program") {
                plot_label_ = "program (" + std::to_string(routes.loudness_weights.size()) + " ch)";
            }
        }
        if (opts.loudness_range) range_.emplace(plan_.range_windows());
        if (!routes.loudness_weights.empty()) {
            channel_ = opts.loudness_mode;
            weights_json_ = routes.weights_json();
            program_.emplace(rate, routes.loudness_weights);
        }
        if (history_) history_->write("tick,end_sample_exclusive,end_s,momentary_lufs,short_term_lufs\n");
    }

    void write(const double* data, std::size_t count) {
        // Multi-channel observations arrive directly from the WAV decoder.
        // SignalStream still visits this sink to consume a complete tail.
        if (program_) return;
        for (std::size_t i = 0; i < count; ++i) {
            if (signal_peak_) signal_peak_->add(data[i]);
            if (auto tick = meter_->add(data[i])) write_tick(*tick);
        }
    }

    void observe(const double* frame) {
        if (auto tick = meter_->add_power(program_->energy(frame))) write_tick(*tick);
    }

    std::uint64_t rows() const { return plan_.history_rows; }
    const GainPlan& gain() const { return gain_.value(); }

    void analyze(double stored_peak) {
        stats_ = meter_->result();
        meter_.reset();  // Release the block buffer before remeasuring any output.
        if (target_) {
            const auto peak = signal_peak_ ? signal_peak_->finalize().true_peak : stored_peak;
            gain_ = plan_gain(stats_.integrated_lufs, peak, *target_, ceiling_);
        }
    }

    void finish(const std::optional<NormalizedLevels>& rendered) {
        const auto& stats = stats_;
        if (plot_) write_loudness_plot(*plot_, *trace_, stats, start_, samples_, rate_, plot_label_);
        if (!report_) return;
        const auto& plan = plan_;
        std::ostringstream out;
        out << "{\n  \"version\": \"" << version << "\",\n"
            << "  \"sample_rate_hz\": " << rate_ << ",\n"
            << "  \"channel\": \"" << channel_ << "\",\n";
        if (program_) out << "  \"channel_weights\": " << weights_json_ << ",\n";
        out << "  \"start_sample\": " << start_ << ",\n"
            << "  \"end_sample_exclusive\": " << start_ + samples_ << ",\n"
            << "  \"samples\": " << samples_ << ",\n"
            << "  \"history_rows\": " << rows() << ",\n"
            << "  \"unused_tail_samples\": " << plan.unused_tail_samples << ",\n"
            << "  \"momentary_blocks\": " << plan.momentary_blocks << ",\n"
            << "  \"short_term_blocks\": " << plan.short_term_blocks << ",\n"
            << "  \"absolute_gate_lufs\": " << number(LoudnessMeter::absolute_gate_lufs) << ",\n"
            << "  \"absolute_blocks\": " << stats.absolute_blocks << ",\n"
            << "  \"relative_gate_lufs\": " << value(stats.relative_gate_lufs) << ",\n"
            << "  \"effective_gate_lufs\": " << value(stats.effective_gate_lufs) << ",\n"
            << "  \"integrated_blocks\": " << stats.integrated_blocks << ",\n"
            << "  \"integrated_lufs\": " << value(stats.integrated_lufs) << ",\n"
            << "  \"max_momentary_lufs\": " << value(stats.max_momentary_lufs) << ",\n"
            << "  \"max_short_term_lufs\": " << value(stats.max_short_term_lufs);
        if (gain_) {
            const auto& gain = *gain_;
            out << ",\n  \"gain_plan\": {\n"
                << "    \"target_lufs\": " << number(gain.target_lufs) << ",\n"
                << "    \"ceiling_dbtp\": " << number(gain.ceiling_dbtp) << ",\n"
                << "    \"input_peak_dbtp\": " << value(gain.input_peak_dbtp) << ",\n"
                << "    \"requested_gain_db\": " << value(gain.requested_gain_db) << ",\n"
                << "    \"peak_limit_db\": " << value(gain.peak_limit_db) << ",\n"
                << "    \"gain_db\": " << value(gain.gain_db) << ",\n"
                << "    \"gain_linear\": " << value(gain.gain_linear) << ",\n"
                << "    \"estimated_lufs\": " << value(gain.estimated_lufs) << ",\n"
                << "    \"estimated_peak_dbtp\": " << value(gain.estimated_peak_dbtp) << ",\n"
                << "    \"peak_limited\": " << (gain.peak_limited ? "true" : "false") << "\n  }";
        }
        if (rendered) {
            out << ",\n  \"normalized_audio\": {\n"
                << "    \"channels\": " << rendered->channels << ",\n"
                << "    \"channel_mask\": " << rendered->channel_mask << ",\n"
                << "    \"integrated_lufs\": " << value(rendered->integrated_lufs) << ",\n"
                << "    \"true_peak_dbtp\": " << number(rendered->true_peak_dbtp) << "\n  }";
        }
        if (range_) {
            const auto range = range_->finalize();
            out << ",\n  \"loudness_range\": {\n"
                << "    \"windows\": " << range.windows << ",\n"
                << "    \"absolute_windows\": " << range.absolute_windows << ",\n"
                << "    \"gated_windows\": " << range.gated_windows << ",\n"
                << "    \"relative_gate_lufs\": " << value(range.relative_gate_lufs) << ",\n"
                << "    \"effective_gate_lufs\": " << value(range.effective_gate_lufs) << ",\n"
                << "    \"low_lufs\": " << value(range.low_lufs) << ",\n"
                << "    \"high_lufs\": " << value(range.high_lufs) << ",\n"
                << "    \"range_lu\": " << value(range.range_lu) << "\n  }";
        }
        out << "\n}\n";
        report_->write(out.str());
    }

private:
    static std::string value(std::optional<double> x, const char* missing = "null") {
        return x ? number(*x) : std::string(missing);
    }

    void write_tick(const LoudnessTick& row) {
        if (trace_) trace_->add(row);
        if (range_ && row.tick >= 30 && row.tick % 10 == 0) range_->add(row.short_term_lufs);
        if (!history_) return;
        const auto end = start_ + row.end;
        history_->write(std::to_string(row.tick) + "," + std::to_string(end) + "," +
                        number(static_cast<double>(end) / rate_) + "," +
                        value(row.momentary_lufs, "") + "," + value(row.short_term_lufs, "") + "\n");
    }

    Output* report_;
    Output* history_;
    Output* plot_;
    std::optional<LoudnessMeter> meter_;
    LoudnessPlan plan_;
    LoudnessStats stats_;
    std::uint64_t start_, samples_;
    unsigned rate_;
    std::string channel_, weights_json_;
    std::optional<ProgramPower> program_;
    std::optional<double> target_;
    double ceiling_;
    std::optional<TruePeakMeter> signal_peak_;
    std::optional<GainPlan> gain_;
    std::optional<LoudnessRange> range_;
    std::optional<LoudnessTrace> trace_;
    std::string plot_label_;
};

}  // namespace sweepglass
