#include "note_detector.hpp"

#include <algorithm>
#include <cmath>
#include <limits>
#include <stdexcept>

namespace sweepglass {
namespace {

bool frequency(double hz) {
    return hz > 0 && std::isfinite(hz);
}

double octaves(double hz, double a4) {
    // Preserve the original pitch CSV arithmetic for normal ratios. For
    // extreme inputs divide only bounded mantissas and add whole octaves.
    int h, a;
    const double mh = std::frexp(hz, &h), ma = std::frexp(a4, &a);
    const int shift = h - a;
    if (shift >= std::numeric_limits<double>::min_exponent &&
        shift < std::numeric_limits<double>::max_exponent) {
        return std::log2(hz / a4);
    }
    return shift + std::log2(mh / ma);
}

}  // namespace

Tuning tune(double hz, double a4_hz) {
    if (!frequency(hz) || !frequency(a4_hz)) {
        throw std::invalid_argument("pitch and A4 must be positive finite frequencies");
    }
    const double midi = 69 + 12 * octaves(hz, a4_hz);
    const int nearest = static_cast<int>(std::floor(midi + 0.5));
    return {nearest, 100 * (midi - nearest)};
}

std::string note_name(int semitone) {
    constexpr const char* names[] = {"C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"};
    // Floor division for negatives without subtracting from INT_MIN.
    const int remainder = semitone % 12;
    const int index = (remainder + 12) % 12;
    const int octave = semitone / 12 - (remainder < 0 ? 2 : 1);
    return std::string(names[index]) + std::to_string(octave);
}

NoteDetector::NoteDetector(double a4_hz, unsigned gap, unsigned minimum)
    : a4_(a4_hz), gap_(gap), minimum_(minimum) {
    if (!frequency(a4_) || gap_ > 65535 || !minimum_) {
        throw std::invalid_argument("invalid note reference, gap or minimum");
    }
}

// Neumaier compensation also handles nearly cancelling signed cents.
void NoteDetector::Sum::add(long double x) {
    const long double total = value + x;
    correction += std::abs(value) >= std::abs(x) ? (value - total) + x : (x - total) + value;
    value = total;
}

long double NoteDetector::Sum::mean(std::uint64_t count) const {
    return (value + correction) / count;
}

std::optional<Note> NoteDetector::update(std::optional<Pitch> pitch) {
    if (finished_) throw std::logic_error("note detector already finished");
    if (next_frame_ == std::numeric_limits<std::uint64_t>::max()) {
        throw std::overflow_error("note frame counter exhausted");
    }
    if (!pitch) {
        const auto frame = next_frame_++;
        if (current_.voiced_frames && frame - current_.last_frame > gap_) return close();
        return std::nullopt;
    }
    if (!(pitch->clarity >= 0 && pitch->clarity <= 1)) {
        throw std::invalid_argument("pitch clarity must be in [0,1]");
    }
    const Tuning tuning = tune(pitch->hz, a4_);
    const auto frame = next_frame_++;
    std::optional<Note> ready;
    if (current_.voiced_frames && current_.semitone != tuning.semitone) ready = close();
    if (!current_.voiced_frames) {
        current_.semitone = tuning.semitone;
        current_.first_frame = frame;
        anchor_ = low_ = high_ = pitch->hz;
    }
    current_.last_frame = frame;
    ++current_.voiced_frames;
    low_ = std::min(low_, pitch->hz);
    high_ = std::max(high_, pitch->hz);
    // Ratios within a note are near 1. Center the logs at its first
    // observation to preserve small detunings at any absolute frequency.
    logs_.add(std::log1p((static_cast<long double>(pitch->hz) - anchor_) / anchor_));
    cents_.add(tuning.cents);
    clarity_.add(pitch->clarity);
    return ready;
}

std::optional<Note> NoteDetector::close() {
    std::optional<Note> result;
    const auto count = current_.voiced_frames;
    if (count >= minimum_) {
        const long double factor = std::exp(logs_.mean(count));
        const long double anchor = anchor_;
        // Bound the mean before multiplying, even at the binary64 limits.
        if (factor <= low_ / anchor) current_.geometric_hz = low_;
        else if (factor >= high_ / anchor) current_.geometric_hz = high_;
        else current_.geometric_hz = static_cast<double>(anchor * factor);
        current_.mean_cents = static_cast<double>(cents_.mean(count));
        current_.mean_clarity = static_cast<double>(clarity_.mean(count));
        result = current_;
    }
    current_ = {};
    logs_ = cents_ = clarity_ = {};
    return result;
}

std::optional<Note> NoteDetector::finish() {
    finished_ = true;
    return close();
}

}  // namespace sweepglass
