#include "cue_strip.hpp"

#include <array>
#include <cmath>
#include <iostream>
#include <limits>
#include <sstream>
#include <stdexcept>
#include <string>

namespace {
using namespace sweepglass;
using U32 = std::uint32_t;
using U64 = std::uint64_t;
constexpr auto max32 = std::numeric_limits<U32>::max();
constexpr auto max64 = std::numeric_limits<U64>::max();

void check(bool ok, const char* what) {
    if (!ok) throw std::runtime_error(what);
}

void word(std::string& bytes, U32 value) {
    for (unsigned j = 0; j < 4; ++j) {
        bytes.push_back(static_cast<char>(value & 255u));
        value >>= 8;
    }
}

CueTable table(const std::vector<Cue>& points) {
    std::string payload;
    word(payload, static_cast<U32>(points.size()));
    for (const auto& point : points) {
        word(payload, point.id);
        word(payload, point.position);
        payload += "data";
        word(payload, 0);
        word(payload, 0);
        word(payload, point.sample);
    }
    std::istringstream input(payload);
    CueTable result;
    result.read(input, payload.size());
    return result;
}

// Independent bounded oracle. Place each cue by comparing to the 191
// interior boundaries in sample units, without using bucket division.
void compare(const CueTable& source, U32 start, U32 samples, unsigned frames,
             unsigned window, unsigned hop, bool spectrum) {
    const CueStrip strip(source, start, samples, frames, window, hop, spectrum);
    const bool centered = spectrum && frames > 1;
    const long double left = centered ? (window - hop) / 2.0L : 0;
    const long double extent = centered ? static_cast<long double>(frames) * hop : samples;
    std::array<CueGroup, 192> expected{};
    for (const auto& point : source.points()) {
        if (point.sample < start || point.sample > U64{start} + samples) continue;
        const long double x = (point.sample - start) - left;
        unsigned column = 0;
        while (column < 191 && x * 192 >= (column + 1) * extent) ++column;
        auto& group = expected[column];
        if (!group.count) {
            group.first_id = point.id;
            group.first_sample = point.sample;
            group.fraction = x < 0 ? 0 : x > extent ? 1 : static_cast<double>(x / extent);
        }
        group.last_id = point.id;
        group.last_sample = point.sample;
        ++group.count;
        if (x < 0) ++group.before;
        if (x > extent) ++group.after;
    }
    std::size_t next = 0;
    for (const auto& want : expected) {
        if (!want.count) continue;
        const auto& got = strip.groups().at(next++);
        check(got.first_id == want.first_id && got.last_id == want.last_id &&
              got.first_sample == want.first_sample && got.last_sample == want.last_sample,
              "group endpoints");
        check(got.count == want.count && got.before == want.before && got.after == want.after,
              "clipping or group counts");
        check(std::abs(got.fraction - want.fraction) < 2e-16, "first marker position");
    }
    check(strip.groups().size() == next, "extra display group");
}

void endpoints() {
    const auto source = table({{18, 0, 103}, {12, 4, 104}, {0, max32, 100}, {5, 0, 104},
                               {6, 0, 99}, {max32, 0, 160}, {23, 7, 152}, {8, 9, 153},
                               {42, 0, 161}, {24, 0, 108}, {4, 0, 160}});
    compare(source, 100, 60, 6, 16, 8, true);
    const CueStrip spectral(source, 100, 60, 6, 16, 8, true);
    const auto& rows = spectral.groups();
    check(rows.size() == 3 && rows.front().count == 4 && rows.front().before == 2 &&
          rows.front().first_id == 0 && rows.front().last_id == 12 &&
          rows.front().fraction == 0, "left boundary and ties");
    check(rows.back().count == 4 && rows.back().after == 3 && rows.back().last_id == max32 &&
          rows.back().fraction == 1, "right boundary and ties");
    check(rows[1].fraction == .5 / 6, "first frame center");
    compare(source, 100, 60, 6, 16, 8, false);
    compare(source, 100, 60, 1, 128, 31, true);
    check(CueStrip(source, 162, 5, 1, 16, 2, true).groups().empty(), "empty selection");
    check(CueStrip(CueTable{}, 0, 1, 1, 16, 2, false).groups().empty(), "absent cues");
}

void dense() {
    static_assert(CueStrip::columns == 192);
    std::vector<Cue> points;
    for (U32 i = 0; i < 65536; ++i) points.push_back({max32 - i, 1234, i});
    const auto source = table(points);
    compare(source, 0, 65535, 1, 65536, 2, false);
    compare(source, 0, 65535, 1, 65536, 2, true);
    compare(source, 0, 65535, 1 + (65535 - 128) / 17, 128, 17, true);
    compare(source, 100, 384, 1, 512, 1, false);
    compare(source, 100, 384, 24, 16, 16, true);
    compare(source, 81, 51, 8, 16, 5, true);
    const CueStrip odd(source, 81, 51, 8, 16, 5, true);
    check(odd.groups().front().before == 6 && odd.groups().back().after == 6, "odd hop clipping");
    const CueStrip waveform(source, 0, 65535, 1, 65536, 1, false);
    check(waveform.groups().size() == 192, "dense display bound");
}

void very_large() {
    const auto source = table({{1, max32, max32}, {2, 0, max32 - 1}});
    const CueStrip wave(source, 0, max64, 1, 16, 8, false);
    const auto& group = wave.groups().at(0);
    check(group.count == 2 && group.before == 0 && group.after == 0 &&
          group.fraction == (max32 - 1) / static_cast<double>(max64), "wide waveform");
    // 2 * hop * frames exceeds 64 bits despite the valid sample count.
    const U64 frames = max64 / 65536;
    const CueStrip spectral(source, 0, max64, frames, 65536, 65536, true);
    const auto& mark = spectral.groups().at(0);
    const auto expected = static_cast<double>((max32 - 1) / (65536.L * frames));
    check(mark.count == 2 && !mark.before && !mark.after && mark.fraction == expected,
          "wide spectrogram");
    check(CueStrip(source, U64{max32} + 1, 500, 1, 16, 8, false).groups().empty(),
          "selection beyond 32-bit offsets");
    compare(source, max32 - 1, 1, 1, 16, 1, false);
    const auto ties = table({{0, 0, max32}, {4, 7, max32}});
    const CueStrip eof(ties, max32 - 1, 1, 1, 16, 1, true);
    check(eof.groups().at(0).count == 2 && eof.groups().front().fraction == 1 &&
          !eof.groups().front().after, "exact EOF");
}

void invalid() {
    const auto bad = [](U64 first, U64 samples, U64 frames, unsigned hop) {
        try { CueStrip strip(CueTable{}, first, samples, frames, 16, hop, true); }
        catch (const std::invalid_argument&) { return; }
        throw std::runtime_error("invalid cue plot geometry accepted");
    };
    bad(0, 0, 1, 1);
    bad(max64, 1, 1, 1);
    bad(0, 30, 0, 1);
    bad(0, 30, 2, 0);
    bad(0, 30, 2, 17);
}
}  // namespace

int main() {
    endpoints();
    dense();
    very_large();
    invalid();
    std::cout << "WAV cue strip tests passed\n";
}
