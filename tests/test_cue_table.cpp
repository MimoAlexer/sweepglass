#include "cue_table.hpp"

#include <array>
#include <initializer_list>
#include <iostream>
#include <limits>
#include <sstream>
#include <stdexcept>
#include <string>

namespace {
using sweepglass::Cue;
using sweepglass::CueTable;
using U32 = std::uint32_t;
using U64 = std::uint64_t;
constexpr auto max32 = std::numeric_limits<U32>::max();
constexpr auto max64 = std::numeric_limits<U64>::max();

void check(bool ok, const char* what) {
    if (!ok) throw std::runtime_error(what);
}

template<class Fn> void invalid(Fn op) {
    try { op(); } catch (const std::runtime_error& error) {
        const std::string text(error.what());
        check(text.find("invalid WAV:") == 0 && text.find("cue") != std::string::npos,
              "unexpected cue diagnostic");
        return;
    }
    throw std::runtime_error("invalid cue accepted");
}

void word(std::string& s, U32 v) {
    for (unsigned i = 0; i < 4; ++i) {
        s.push_back(static_cast<char>(v % 256));
        v /= 256;
    }
}

void point(std::string& s, Cue cue) {
    word(s, cue.id);
    word(s, cue.position);
    s += "data";
    word(s, 0);
    word(s, 0);
    word(s, cue.sample);
}

std::string payload(std::initializer_list<Cue> points) {
    std::string s;
    word(s, static_cast<U32>(points.size()));
    for (const auto& cue : points) point(s, cue);
    return s;
}

void ordering() {
    const auto data = payload({{max32, 8, 7}, {71, 1, max32}, {3, 0, 7},
                               {0, max32, 7}, {91, 0x01234567, 0}});
    std::istringstream stream("abcd" + data + "RIFF");
    stream.seekg(4);
    CueTable cues;
    cues.read(stream, data.size());
    check(stream.get() == 'R', "read into following RIFF chunk");
    const auto& p = cues.points();
    check(p.size() == 5 && p[0].id == 91 && p[0].sample == 0 &&
          p[0].position == 0x01234567, "first cue or raw position");
    check(p[1].id == 0 && p[1].position == max32 && p[2].id == 3 &&
          p[3].id == max32 && p[4].sample == max32, "cue order");
    check(cues.sample_for(0) == 7 && cues.sample_for(91) == 0 &&
          cues.sample_for(max32) == 7 && cues.sample_for(71) == max32 &&
          !cues.sample_for(5), "cue lookup");
    check(cues.count(0, 0) == 1 && cues.count(0, 7) == 4 &&
          cues.count(7, 7) == 3 && cues.count(1, 6) == 0 &&
          cues.count(7, max32) == 4 && cues.count(max32, max64) == 1 &&
          cues.count(U64{max32} + 1, max64) == 0 && cues.count(0, max64) == 5 &&
          cues.count(8, 7) == 0, "closed interval count");
    cues.validate(max32);
    cues.validate(max64);
    invalid([&] { cues.validate(max32 - 1); });
    invalid([&] { cues.read(stream, 4); });
    check(stream.get() == 'I' && cues.points().size() == 5, "duplicate chunk consumed data");
}

void empty() {
    CueTable table;
    check(table.points().empty() && !table.sample_for(0) && table.count(0, max64) == 0,
          "absent chunk");
    table.validate(0);
    std::istringstream empty_chunk(payload({}));
    table.read(empty_chunk, 4);
    table.validate(0);
    check(table.points().empty() && !table.sample_for(0), "zero-entry chunk");
    std::istringstream second(payload({{0, 0, 0}}));
    invalid([&] { table.read(second, 28); });
    CueTable at_zero;
    at_zero.read(second, 28);
    at_zero.validate(0);
    check(at_zero.count(0, 0) == 1, "zero-length EOF");
}

void malformed() {
    const auto proper = payload({{1, max32, 30}, {0, 7, 16}});
    CueTable table;
    const auto bad = [&](const std::string& bytes, U64 size, bool exceptions = false) {
        std::istringstream stream(bytes);
        if (exceptions) stream.exceptions(std::ios::badbit | std::ios::failbit);
        invalid([&] { table.read(stream, size); });
        check(table.points().empty() && !table.sample_for(1), "partially published cue data");
    };
    for (std::size_t i = 0; i < proper.size(); ++i) {
        bad(proper.substr(0, i), proper.size());
        bad(proper.substr(0, i), proper.size(), true);
    }
    for (U64 size = 0; size < 100; ++size) {
        if (size != proper.size()) bad(proper + std::string(100, 'x'), size);
    }
    for (U32 count : {0u, 1u, 3u, 65537u, max32}) {
        std::string bytes;
        word(bytes, count);
        bad(bytes + proper.substr(4), proper.size());
    }
    for (U64 size : {max64, 4 + U64{24} * 65537, 4 + U64{24} * max32}) {
        std::istringstream stream(proper);
        invalid([&] { table.read(stream, size); });
        check(stream.tellg() == 0, "unbounded size should fail before reading");
    }
    for (std::size_t i = 8; i < 20; ++i) {
        auto altered = proper;
        altered[4 + 24 + i] = 'X';
        bad(altered, altered.size());
    }
    const auto duplicate = payload({{0, 4, 0}, {77, 3, 2}, {0, 5, max32}});
    bad(duplicate, duplicate.size());
    bad(payload({{max32, 1, 7}, {max32, 1, 7}}), 52);
    std::istringstream clean(proper);
    table.read(clean, proper.size());
    table.validate(30);
    invalid([&] { table.validate(29); });
}

void full_table() {
    static_assert(CueTable::limit == 65536);
    std::string bytes;
    bytes.reserve(4 + 24 * CueTable::limit);
    word(bytes, CueTable::limit);
    std::array<unsigned, 1597> histogram{};
    for (U32 i = 0; i < CueTable::limit; ++i) {
        const U32 sample = i * 7919 % 1597;
        point(bytes, {max32 - i, i, sample});
        ++histogram[sample];
    }
    std::istringstream source(bytes);
    CueTable table;
    table.read(source, bytes.size());
    table.validate(1596);
    const auto& points = table.points();
    check(points.size() == CueTable::limit && !table.sample_for(1), "limit boundary");
    for (std::size_t i = 0; i < points.size(); ++i) {
        const auto& cue = points[i];
        check(cue.position == max32 - cue.id && cue.sample == cue.position * 7919 % 1597,
              "mismatched raw cue fields");
        check(table.sample_for(cue.id) == cue.sample, "full-table ID index");
        if (i) {
            const auto& prior = points[i - 1];
            check(prior.sample < cue.sample || (prior.sample == cue.sample && prior.id < cue.id),
                  "unsorted cue table");
        }
    }
    std::size_t prefix = 0;
    for (std::size_t i = 0; i < histogram.size(); ++i) {
        prefix += histogram[i];
        check(table.count(i, i) == histogram[i] && table.count(0, i) == prefix,
              "histogram lookup");
    }
}
}  // namespace

int main() {
    empty();
    ordering();
    malformed();
    full_table();
    std::cout << "WAV cue table tests passed\n";
}
