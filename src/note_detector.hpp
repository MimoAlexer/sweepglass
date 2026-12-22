#pragma once

#include "pitch.hpp"

#include <cstdint>
#include <optional>
#include <string>

namespace sweepglass {

struct Tuning {
    int semitone;  // A4 = 69. Half steps round toward the higher note.
    double cents;
};

Tuning tune(double hz, double a4_hz);
std::string note_name(int semitone);

struct Note {
    int semitone;
    std::uint64_t first_frame, last_frame, voiced_frames;  // Inclusive voiced endpoints.
    double geometric_hz, mean_cents, mean_clarity;
};

// Each call advances one frame from zero. Missing observations may bridge
// identical notes, but never contribute to the count or the averages.
class NoteDetector {
public:
    NoteDetector(double a4_hz, unsigned gap, unsigned minimum);
    std::optional<Note> update(std::optional<Pitch> pitch);
    std::optional<Note> finish();

private:
    struct Sum {
        long double value = 0, correction = 0;
        void add(long double x);
        long double mean(std::uint64_t count) const;
    };
    std::optional<Note> close();

    double a4_;
    unsigned gap_, minimum_;
    std::uint64_t next_frame_ = 0;
    Note current_{};
    Sum logs_, cents_, clarity_;
    double anchor_ = 0, low_ = 0, high_ = 0;
    bool finished_ = false;
};

}  // namespace sweepglass
