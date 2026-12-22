#include "cue_encode.hpp"

#include <array>
#include <iostream>
#include <limits>
#include <sstream>
#include <stdexcept>
#include <string>

namespace {
using namespace sweepglass;
using Bytes = std::vector<unsigned char>;
using U32 = std::uint32_t;
using U64 = std::uint64_t;
constexpr auto max32 = std::numeric_limits<U32>::max();
constexpr auto max64 = std::numeric_limits<U64>::max();

void check(bool ok, const char* what) {
    if (!ok) throw std::runtime_error(what);
}

template<class Fn> void reject(Fn op) {
    try { op(); } catch (const std::invalid_argument&) { return; }
    throw std::runtime_error("oversized cue table accepted");
}

U32 word(const Bytes& bytes, std::size_t pos) {
    U32 value = 0;
    for (unsigned i = 4; i > 0; --i) value = value * 256 + bytes.at(pos + i - 1);
    return value;
}

CueTable decode(const Bytes& bytes) {
    check(bytes.size() >= 12 && std::string(bytes.begin(), bytes.begin() + 4) == "cue ",
          "missing cue header");
    check(word(bytes, 4) == bytes.size() - 8, "payload size");
    std::istringstream payload(std::string(bytes.begin() + 8, bytes.end()));
    CueTable table;
    table.read(payload, word(bytes, 4));
    check(payload.peek() == std::char_traits<char>::eof(), "extra bytes");
    return table;
}

void verify(const Bytes& bytes, const std::vector<Cue>& expected) {
    if (expected.empty()) {
        check(bytes.empty(), "empty selection must omit chunk");
        return;
    }
    check(bytes.size() == 12 + 24 * expected.size() && word(bytes, 8) == expected.size(),
          "complete chunk size or cue count");
    const auto table = decode(bytes);
    check(table.points().size() == expected.size(), "read-back count");
    for (std::size_t i = 0; i < expected.size(); ++i) {
        const auto& point = expected[i];
        const auto& actual = table.points()[i];
        // Check the physical ordering as well as the reader's sorted view.
        const auto p = 12 + 24 * i;
        check(word(bytes, p) == point.id && word(bytes, p + 4) == point.sample &&
              word(bytes, p + 20) == point.sample, "encoded order, ID or offsets");
        check(actual.id == point.id && actual.position == point.sample &&
              actual.sample == point.sample, "read-back fields");
    }
}

void layout() {
    const Bytes file{
        'c','u','e',' ', 28,0,0,0, 1,0,0,0,
        0x01,0xef,0xcd,0xab, 0x78,0x56,0x34,0x12, 'd','a','t','a',
        0,0,0,0, 0,0,0,0, 0x78,0x56,0x34,0x12
    };
    const std::vector<Cue> points{{0xabcdef01, 19, 0x12345678}};
    check(encode_cues(points) == file, "canonical one-point chunk");
    verify(file, points);
    check(encode_cues(std::vector<Cue>{}).empty(), "empty standalone list");
    check(encode_cues(CueTable{}, 0, max64).empty(), "absent source chunk");
}

void selections() {
    const std::vector<Cue> points{
        {17, 0, 0}, {max32, 0, 1}, {0, 0, 5}, {4, 0, 5}, {9, 0, 5},
        {5, 0, 255}, {6, 0, 256}, {7, 0, max32 - 1}, {18, 0, max32}
    };
    auto raw = encode_cues(points);
    // Simulate unrelated, nonzero source dwPosition fields.
    for (std::size_t i = 0; i < points.size(); ++i) {
        for (unsigned j = 0; j < 4; ++j) raw[16 + 24 * i + j] = 0xff;
    }
    const auto source = decode(raw);
    const std::array<U64, 14> bounds{0, 1, 2, 4, 5, 6, 254, 255, 256, 257,
                                      max32 - 1, max32, U64{max32} + 1, max64};
    for (auto start : bounds) {
        for (auto end : bounds) {
            std::vector<Cue> expected;
            for (const auto& cue : points) {
                if (cue.sample >= start && cue.sample <= end) {
                    expected.push_back({cue.id, 0, static_cast<U32>(cue.sample - start)});
                }
            }
            const auto chunk = encode_cues(source, start, end);
            verify(chunk, expected);
            if (!chunk.empty()) decode(chunk).validate(end - start);
        }
    }
    check(source.points().front().position == max32 && source.sample_for(4) == 5,
          "source table mutated");
}

void limits() {
    check(cue_bytes(0) == 0 && cue_bytes(1) == 36 && cue_bytes(65536) == 1572876,
          "complete cue sizes");
    reject([] { cue_bytes(65537); });
    reject([] { cue_bytes(std::numeric_limits<std::size_t>::max()); });
    std::vector<Cue> points;
    for (U32 i = 0; i < 65536; ++i) {
        points.push_back({max32 - i, 0, static_cast<U32>(U64{i} * 65537)});
    }
    const auto encoded = encode_cues(points);
    verify(encoded, points);
    const auto table = decode(encoded);
    check(encode_cues(table, 0, max64) == encoded, "full-size read/write identity");
    verify(encode_cues(table, max32, max64), {{max32 - 65535, 0, 0}});
    points.insert(points.begin(), Cue{0, 0, 0});
    reject([&] { encode_cues(points); });
}
}  // namespace

int main() {
    layout();
    selections();
    limits();
    std::cout << "WAV cue encoder tests passed\n";
}
