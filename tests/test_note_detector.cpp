#include "note_detector.hpp"

#include <cmath>
#include <iostream>
#include <limits>
#include <random>
#include <stdexcept>
#include <vector>

namespace {
using namespace sweepglass;

constexpr double nan_hz = std::numeric_limits<double>::quiet_NaN();
constexpr double inf = std::numeric_limits<double>::infinity();
constexpr double high = std::numeric_limits<double>::max();
constexpr double low = std::numeric_limits<double>::denorm_min();

void check(bool ok, const char* what) {
    if (!ok) throw std::runtime_error(what);
}

template<class Error = std::invalid_argument, class Op>
void reject(Op op) {
    try { op(); } catch (const Error&) { return; }
    throw std::runtime_error("invalid note input accepted");
}

void tuning() {
    check(note_name(69) == "A4" && note_name(61) == "C#4", "note spelling");
    check(note_name(0) == "C-1" && note_name(-1) == "B-2" &&
          note_name(-12) == "C-2" && note_name(-13) == "B-3", "negative octaves");
    if (std::numeric_limits<int>::digits == 31) {
        check(note_name(std::numeric_limits<int>::min()) == "E-178956972", "INT_MIN name");
        check(note_name(std::numeric_limits<int>::max()) == "G178956969", "INT_MAX name");
    }
    const auto half = tune(440 * std::exp2(1.0 / 24), 440);
    check(half.semitone == 70 && half.cents == -50, "half step rounds up");
    for (int step = -120; step <= 140; ++step) {
        for (double fraction : {-.501, -.5, -.499, .0, .499, .5, .501}) {
            const double hz = 440 * std::exp2((step + fraction - 69) / 12);
            // Exact regression against the original pitch CSV expression.
            const double midi = 69 + 12 * std::log2(hz / 440.0);
            const int nearest = static_cast<int>(std::floor(midi + .5));
            const auto got = tune(hz, 440);
            check(got.semitone == nearest && got.cents == 100 * (midi - nearest),
                  "default pitch CSV mismatch");
        }
    }
    for (double hz : {low, 1e-300, 1., 440., 1e300, high}) {
        for (double a4 : {low, 1e-300, 440., 1e300, high}) {
            const long double midi = 69 + 12 * (std::log2(static_cast<long double>(hz))
                                              - std::log2(static_cast<long double>(a4)));
            const int nearest = static_cast<int>(std::floor(midi + .5L));
            const auto got = tune(hz, a4);
            check(got.semitone == nearest && std::abs(got.cents - (midi - nearest) * 100) < 1e-9L,
                  "extreme tuning ratio");
        }
    }
}

void endpoints() {
    const Pitch a{440, .25}, b{493.883301, .8};
    NoteDetector notes(440, 2, 2);
    check(!notes.update(std::nullopt) && !notes.update(a), "leading quiet frame");
    check(!notes.update({}) && !notes.update({}), "before gap limit");
    check(!notes.update(Pitch{442, .75}), "gap should bridge");
    const auto first = notes.update(b);
    check(first && first->semitone == 69 && first->first_frame == 1 &&
          first->last_frame == 4 && first->voiced_frames == 2, "note switch");
    check(first->mean_clarity == .5 && std::abs(first->geometric_hz - std::sqrt(440. * 442)) < 1e-12,
          "averages exclude gaps");
    check(!notes.update(b) && !notes.update({}) && !notes.update({}), "second note");
    const auto second = notes.update({});
    check(second && second->first_frame == 5 && second->last_frame == 6 &&
          second->semitone == 71 && second->voiced_frames == 2, "expired gap");
    check(!notes.update(a) && !notes.update({}) && !notes.finish(), "voiced minimum");
    check(!notes.finish(), "repeated EOF");
    reject<std::logic_error>([&] { notes.update({}); });

    NoteDetector empty(440, 0, 1);
    check(!empty.finish() && !empty.finish(), "empty EOF");
    reject<std::logic_error>([&] { empty.update(a); });
    NoteDetector immediate(440, 0, 1);
    check(!immediate.update(a) && immediate.update({}).value().last_frame == 0, "zero gap");
    check(!immediate.update(a), "new note");
    const auto final = immediate.finish();
    check(final && final->first_frame == 2 && final->last_frame == 2 &&
          final->geometric_hz == 440, "EOF emits last note");

    NoteDetector longest(440, 65535, 2);
    longest.update(a);
    for (unsigned i = 0; i < 65535; ++i) check(!longest.update({}), "gap limit");
    check(!longest.update(a), "long bridge");
    const auto bridged = longest.finish();
    check(bridged && bridged->last_frame == 65536 && bridged->voiced_frames == 2, "longest gap");
}

void bad_inputs() {
    for (double x : {0., -1., nan_hz, inf, -inf}) {
        reject([&] { NoteDetector invalid(x, 0, 1); });
        reject([&] { tune(x, 440); });
        reject([&] { tune(440, x); });
    }
    reject([] { NoteDetector invalid(440, 65536, 1); });
    reject([] { NoteDetector invalid(440, 1, 0); });
    NoteDetector meter(440, 0, 2);
    meter.update(Pitch{440, 0});
    for (double x : {nan_hz, inf, -inf, -1., 0.}) reject([&] { meter.update(Pitch{x, .8}); });
    for (double x : {nan_hz, inf, -inf, -low, std::nextafter(1., 2.)}) {
        reject([&] { meter.update(Pitch{220, x}); });
    }
    meter.update(Pitch{440, 1});
    const auto intact = meter.finish();
    check(intact && intact->first_frame == 0 && intact->last_frame == 1 &&
          intact->mean_clarity == .5, "invalid update consumed a frame");
    NoteDetector many(440, 0, std::numeric_limits<unsigned>::max());
    many.update(Pitch{440, 1});
    check(!many.finish(), "large minimum");
}

struct Hit {
    unsigned frame;
    int note;
    Pitch pitch;
};

// Offline oracle. Partition a sparse list of known note IDs by consecutive
// hit distances, independent of absent-frame state and streaming tuning.
void compare_batch() {
    std::mt19937 generator(7331);
    std::uniform_real_distribution<double> detune(-48, 48), clarity(0, 1);
    for (double a4 : {432., 440., 442.5}) {
        std::vector<Hit> hits;
        int note = -4;
        constexpr unsigned frames = 8000;
        for (unsigned i = 0; i < frames; ++i) {
            if (generator() % 5 < 2) continue;
            if (generator() % 8 == 0) note = static_cast<int>(generator() % 121) - 12;
            const auto hz = a4 * std::exp2((note - 69 + detune(generator) / 100) / 12);
            hits.push_back({i, note, Pitch{hz, clarity(generator)}});
        }
        for (unsigned gap : {0u, 1u, 4u, 65535u}) {
            for (unsigned minimum : {1u, 2u, 7u}) {
                NoteDetector meter(a4, gap, minimum);
                std::vector<Note> got;
                std::size_t next = 0;
                for (unsigned i = 0; i < frames; ++i) {
                    std::optional<Pitch> x;
                    if (next < hits.size() && hits[next].frame == i) x = hits[next++].pitch;
                    if (const auto ready = meter.update(x)) got.push_back(*ready);
                }
                if (const auto tail = meter.finish()) got.push_back(*tail);
                std::size_t emitted = 0;
                for (std::size_t first = 0, end; first < hits.size(); first = end) {
                    end = first + 1;
                    while (end < hits.size() && hits[end].note == hits[first].note &&
                           hits[end].frame - hits[end - 1].frame <= gap + 1) ++end;
                    if (end - first < minimum) continue;
                    const Note& run = got.at(emitted++);
                    check(run.semitone == hits[first].note && run.first_frame == hits[first].frame &&
                          run.last_frame == hits[end - 1].frame && run.voiced_frames == end - first,
                          "batch segmentation mismatch");
                    long double log_sum = 0, clarity_sum = 0;
                    for (auto k = first; k < end; ++k) {
                        log_sum += std::log(static_cast<long double>(hits[k].pitch.hz));
                        clarity_sum += hits[k].pitch.clarity;
                    }
                    const auto hz = std::exp(log_sum / (end - first));
                    const auto cents = 1200 * std::log2(hz / a4) + 100 * (69 - hits[first].note);
                    check(std::abs(run.geometric_hz / hz - 1) < 1e-14L &&
                          std::abs(run.mean_cents - cents) < 5e-12L &&
                          std::abs(run.mean_clarity - clarity_sum / (end - first)) < 2e-15L,
                          "batch averages mismatch");
                }
                check(got.size() == emitted, "unexpected interval");
            }
        }
    }
}

void precision() {
    for (double hz : {low, 3 * low, 1e-280, 1e290, high}) {
        NoteDetector meter(440, 1, 1);
        for (unsigned i = 0; i < 32; ++i) meter.update(Pitch{hz, 1});
        const auto fit = meter.finish();
        check(fit && fit->geometric_hz == hz && fit->mean_clarity == 1, "constant frequency");
    }
    for (double a4 : {1e-300, 440., high}) {
        const double other = a4 * .98;
        NoteDetector meter(a4, 0, 1);
        for (unsigned i = 0; i < 100000; ++i) {
            check(!meter.update(Pitch{a4, .25}) && !meter.update(Pitch{other, .75}), "stable note");
        }
        const auto fit = meter.finish();
        check(fit && fit->voiced_frames == 200000 && fit->mean_clarity == .5 &&
              std::abs(fit->geometric_hz / a4 - std::sqrt(.98)) < 5e-16 &&
              std::abs(fit->mean_cents - 600 * std::log2(.98)) < 2e-12, "long interval");
    }
}

}  // namespace

int main() {
    tuning();
    endpoints();
    bad_inputs();
    compare_batch();
    precision();
    std::cout << "Note detector tests passed\n";
}
