#include "tracker.hpp"

#include <algorithm>
#include <cmath>
#include <cstddef>
#include <limits>
#include <stdexcept>

namespace sweepglass {
namespace {

constexpr std::size_t max_detections = 32;
constexpr double infinity = std::numeric_limits<double>::infinity();
// A speed-compatible but implausible reversal can cost more than a birth.
constexpr double birth_cost = 2.25;

// Rectangular Hungarian assignment. Each row (detection) must take one
// distinct column (a live track or a birth). Each row has an affordable
// birth option, so even a completely gated row has a finite augmenting path.
// Rows and columns are scanned in order, retaining the first exact tie.
std::vector<std::size_t> assign(const std::vector<double>& cost, std::size_t rows,
                                std::size_t cols) {
    // Index zero denotes the root of each alternating search.
    std::vector<double> row_price(rows + 1), col_price(cols + 1), slack(cols + 1);
    std::vector<std::size_t> owner(cols + 1), previous(cols + 1);
    std::vector<bool> used(cols + 1);
    for (std::size_t row = 1; row <= rows; ++row) {
        owner[0] = row;
        std::size_t col = 0;
        std::fill(slack.begin(), slack.end(), infinity);
        std::fill(used.begin(), used.end(), false);
        do {
            used[col] = true;
            const std::size_t r = owner[col];
            double delta = infinity;
            std::size_t next = 0;
            for (std::size_t j = 1; j <= cols; ++j) {
                if (used[j]) {
                    continue;
                }
                const double reduced = cost[(r - 1) * cols + j - 1] -
                                       row_price[r] - col_price[j];
                if (reduced < slack[j]) {
                    slack[j] = reduced;
                    previous[j] = col;
                }
                if (slack[j] < delta) {
                    delta = slack[j];
                    next = j;
                }
            }
            for (std::size_t j = 0; j <= cols; ++j) {
                if (used[j]) {
                    row_price[owner[j]] += delta;
                    col_price[j] -= delta;
                } else {
                    slack[j] -= delta;
                }
            }
            col = next;
        } while (owner[col] != 0);
        do {
            const std::size_t from = previous[col];
            owner[col] = owner[from];
            col = from;
        } while (col != 0);
    }
    return owner;  // One-based row index for each column, zero if unused.
}

}  // namespace

Tracker::Tracker(double max_step_bins, unsigned max_gap)
    : max_step_(max_step_bins), max_gap_(max_gap) {
    if (!(max_step_ >= 0.01 && max_step_ <= 32768.0) || max_gap_ > 12) {
        throw std::invalid_argument("track step must be 0.01..32768 bins and gap 0..12 frames");
    }
    tracks_.reserve(max_detections * (max_gap_ + 1));
}

void Tracker::Track::append(double bin, double level) {
    const auto kept = static_cast<std::size_t>(
        std::min<std::uint64_t>(point, history.size() - 1));
    for (std::size_t i = kept; i > 0; --i) {
        history[i] = history[i - 1];
        history[i].age += gap + 1;
    }
    history[0] = {bin, 0};
    ++point;
    gap = 0;
    log_level = level;

    // Least-squares velocity across up to 16 hits smooths integer-bin
    // stair steps. Use actual elapsed frames, including missed observations.
    if (kept != 0) {
        double time = 0.0, delta = 0.0, time2 = 0.0, product = 0.0;
        for (std::size_t i = 1; i <= kept; ++i) {
            const double t = -static_cast<double>(history[i].age);
            const double shift = history[i].bin - bin;
            time += t;
            delta += shift;
            time2 += t * t;
            product += t * shift;
        }
        const double count = static_cast<double>(kept + 1);
        velocity = (count * product - time * delta) / (count * time2 - time * time);
        // The fitted line also recovers sub-bin motion when the last
        // several observations rounded to the same bin.
        intercept_shift = (delta - velocity * time) / count;
    }
}

double Tracker::Track::cost(double bin, double level, double max_step) const {
    const double elapsed = gap + 1;
    const double gate = max_step * elapsed;
    const double last = history[0].bin;
    // Gate against the observation, never against a potentially bad forecast.
    // Allow only floating-point roundoff at the inclusive boundary.
    const double roundoff = 4.0 * std::numeric_limits<double>::epsilon() *
                            std::max({1.0, bin, last});
    if (std::abs(bin - last) > gate + roundoff) {
        return infinity;
    }
    const double limit = 0.5 * std::min(1.0, max_step);
    const double predicted = last + std::clamp(intercept_shift, -limit, limit) +
                             velocity * elapsed;
    const double error = std::abs(bin - predicted) / gate;
    const double travel = std::abs(bin - last) / gate;
    // Level changes saturate at a 16x amplitude ratio. Keep these secondary
    // terms small in absolute bin units even with a very wide speed gate.
    const double level_change = std::min(1.0, std::abs(level - log_level) / 4.0);
    // A new trajectory has little evidence for its speed. Decay the
    // preference for a confirmed line smoothly with the observation count.
    // A single prior hit can still match at the full displacement limit.
    const double uncertainty = 2.0 / (1.0 + static_cast<double>(point));
    const double penalty = (0.01 * (level_change + gap) + uncertainty) / std::max(1.0, max_step);
    return 0.55 * error + 0.45 * error * error + 0.05 * travel + penalty;
}

std::vector<Association> Tracker::update(const std::vector<Detection>& detections) {
    const std::size_t rows = detections.size();
    if (rows > max_detections) {
        throw std::invalid_argument("at most 32 detections per frame");
    }
    const std::size_t cols = tracks_.size() + rows;
    std::vector<double> costs(rows * cols, birth_cost);
    std::array<double, max_detections> levels{};
    for (std::size_t i = 0; i < rows; ++i) {
        const auto& d = detections[i];
        if (!(d.bin >= 0.0 && d.bin <= 32768.0 && d.amplitude > 0.0) ||
            !std::isfinite(d.amplitude)) {
            throw std::invalid_argument("invalid detection bin or amplitude");
        }
        levels[i] = std::log2(d.amplitude);
        for (std::size_t j = 0; j < tracks_.size(); ++j) {
            costs[i * cols + j] = tracks_[j].cost(d.bin, levels[i], max_step_);
        }
    }

    const auto owner = assign(costs, rows, cols);
    std::vector<Association> result(rows);
    std::size_t births = rows;
    for (std::size_t j = 0; j < tracks_.size(); ++j) {
        if (owner[j + 1] != 0) {
            --births;
            if (tracks_[j].point == std::numeric_limits<std::uint64_t>::max()) {
                throw std::overflow_error("track point counter exhausted");
            }
        }
    }
    if (births > std::numeric_limits<std::uint64_t>::max() - last_id_) {
        throw std::overflow_error("track IDs exhausted");
    }

    for (std::size_t j = 0; j < tracks_.size(); ++j) {
        auto& track = tracks_[j];
        if (owner[j + 1] == 0) {
            ++track.gap;
            continue;
        }
        const std::size_t i = owner[j + 1] - 1;
        result[i] = {track.id, track.point + 1, track.gap};
        track.append(detections[i].bin, levels[i]);
    }
    // Each survivor was last hit in one of max_gap+1 frames. Thus at most
    // 32*(max_gap+1) tracks remain after births, regardless of stream length.
    tracks_.erase(std::remove_if(tracks_.begin(), tracks_.end(),
                                 [this](const Track& t) { return t.gap > max_gap_; }),
                  tracks_.end());
    for (std::size_t i = 0; i < rows; ++i) {
        if (result[i].id == 0) {
            auto& track = tracks_.emplace_back();
            track.id = ++last_id_;
            track.append(detections[i].bin, levels[i]);
            result[i] = {track.id, 1, 0};
        }
    }
    return result;
}

}  // namespace sweepglass
