#include "align.hpp"

#include <algorithm>
#include <iostream>
#include <limits>
#include <random>
#include <stdexcept>

namespace {

using sweepglass::StereoAligner;
using Samples = std::vector<double>;

void check(bool pass, const char* message) {
    if (!pass) throw std::runtime_error(message);
}

void check_signs() {
    const Samples left{0.125, 0.25, 0.375, 0.5, 0.625, 0.75};
    const Samples right{-1, -1, 0.5, -1, 0.125, -1};
    StereoAligner positive(2, true), negative(-2, true), direct(0, false);
    check(positive.push(left.data(), right.data(), 2).empty(), "positive warmup");
    check(negative.push(left.data(), right.data(), 2).empty(), "negative warmup");
    check(positive.clipped() == 0 && negative.clipped() == 0, "warmup counted as clipping");
    check(positive.push(left.data() + 2, right.data() + 2, 4) ==
          Samples{0.125, -0.5, 0.25, 1, 0.375, -0.125, 0.5, 1}, "positive alignment");
    check(negative.push(left.data() + 2, right.data() + 2, 4) ==
          Samples{0.375, 1, 0.5, 1, 0.625, -0.5, 0.75, 1}, "negative alignment");
    check(positive.clipped() == 2 && negative.clipped() == 3, "discarded rail clipping");
    check(negative.push(nullptr, nullptr, 0).empty() && negative.clipped() == 3,
          "empty block flushed a held rail");
    check(direct.push(left.data(), right.data(), 3) ==
          Samples{0.125, -1, 0.25, -1, 0.375, 0.5}, "unaltered interleaving");
    check(direct.clipped() == 0, "disabled inversion counted rails");

    constexpr double adjacent = -1.0 + 1.0 / 2147483648.0;
    const Samples rails{-1, adjacent, -1, 0};
    StereoAligner invert(0, true);
    check(invert.push(rails.data(), rails.data(), rails.size()) ==
          Samples{-1, 1, adjacent, -adjacent, -1, 1, 0, 0}, "zero-lag inversion");
    check(invert.clipped() == 2, "PCM32 neighboring code counted as rail");
}

double left_at(std::size_t index) {
    return (static_cast<double>((index * 137 + 23) % 65536) - 32768) / 32768;
}

double right_at(std::size_t index) {
    if (index % 13 == 0 || index % 31 == 4) return -1.0;
    return (static_cast<double>((index * 53 + 11) % 65536) - 32768) / 32768;
}

// Compare each returned block with the original selection's direct indexing.
// The input blocks are overwritten between calls to catch retained pointers.
void check_layout(int lag, bool invert, std::size_t length, const std::vector<std::size_t>& chunks) {
    const auto l_skip = static_cast<std::size_t>(std::max(-lag, 0));
    const auto r_skip = static_cast<std::size_t>(std::max(lag, 0));
    const auto skip = l_skip + r_skip;
    StereoAligner align(lag, invert);
    Samples l, r;
    std::size_t seen = 0, emitted = 0, block = 0;
    std::uint64_t clipped = 0;
    while (seen < length) {
        const auto count = std::min(length - seen, chunks[block++ % chunks.size()]);
        l.resize(count);
        r.resize(count);
        for (std::size_t i = 0; i < count; ++i) {
            l[i] = left_at(seen + i);
            r[i] = right_at(seen + i);
        }
        const auto& out = align.push(l.data(), r.data(), count);
        seen += count;
        const auto ready = seen > skip ? seen - skip : 0;
        check(out.size() == 2 * (ready - emitted), "wrong number of ready stereo samples");
        for (std::size_t i = 0; i < out.size(); i += 2, ++emitted) {
            const double expected_l = left_at(emitted + l_skip);
            const double expected_r = right_at(emitted + r_skip);
            if (invert && expected_r == -1.0) ++clipped;
            check(out[i] == expected_l && out[i + 1] == (invert ? -expected_r : expected_r),
                  "chunked alignment differs from direct indexing");
        }
        check(align.clipped() == clipped, "per-block clip count");
    }
    check(align.push(nullptr, nullptr, 0).empty(), "unpaired suffix leaked");
    check(align.clipped() == clipped, "unpaired suffix counted");
    check(emitted == (length > skip ? length - skip : 0), "selection length");
}

void check_chunking() {
    for (bool invert : {false, true}) {
        for (int lag : {-7, -1, 0, 1, 7}) {
            for (unsigned n : {0u, 1u, 6u, 7u, 8u, 127u}) {
                check_layout(lag, invert, n, {1});
                check_layout(lag, invert, n, {0, 3, 0, 1, 9, 17, 4});
                check_layout(lag, invert, n, {65536});
            }
        }
        for (int lag : {-32768, -32767, 0, 32767, 32768}) {
            check_layout(lag, invert, 196611, {65536});
            check_layout(lag, invert, 196611, {32767, 0, 1, 1, 65536, 3, 71});
        }
    }
    std::mt19937 rng(817);
    std::uniform_int_distribution<int> lag(-512, 512);
    for (unsigned i = 0; i < 256; ++i) {
        std::vector<std::size_t> chunks;
        for (int j = 0; j < 17; ++j) chunks.push_back(1 + rng() % 137);
        check_layout(lag(rng), i % 2 != 0, 1 + rng() % 4096, chunks);
    }
}

template<class Function>
void rejects(Function fn) {
    try {
        fn();
    } catch (const std::invalid_argument&) {
        return;
    }
    throw std::runtime_error("invalid alignment input accepted");
}

void check_validation() {
    for (int lag : {std::numeric_limits<int>::min(), -32769, 32769,
                    std::numeric_limits<int>::max()}) {
        rejects([&] { StereoAligner bad(lag, false); });
    }
    StereoAligner align(-1, true);
    double rail = -1, silence = 0;
    check(align.push(&silence, &rail, 1).empty(), "warmup should be empty");
    rejects([&] { align.push(nullptr, &silence, 1); });
    rejects([&] { align.push(&silence, nullptr, 1); });
    rejects([&] { align.push(&silence, &silence, 65537); });
    check(align.push(&silence, &silence, 1) == Samples{0, 1} && align.clipped() == 1,
          "invalid block changed history");
}

}  // namespace

int main() {
    try {
        check_signs();
        check_chunking();
        check_validation();
        std::cout << "Stereo alignment tests passed (456 chunk layouts)\n";
    } catch (const std::exception& error) {
        std::cerr << "Stereo alignment test failed: " << error.what() << '\n';
        return 1;
    }
}
