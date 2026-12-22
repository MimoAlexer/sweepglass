#include "float64.hpp"

#include <algorithm>
#include <cfenv>
#include <cmath>
#include <cstring>
#include <iostream>
#include <limits>
#include <random>
#include <stdexcept>

namespace {
using namespace sweepglass;
using U64 = std::uint64_t;
using Bytes = std::vector<unsigned char>;
constexpr U64 max32 = std::numeric_limits<std::uint32_t>::max();
constexpr U64 max_file = std::numeric_limits<std::int64_t>::max();

void check(bool ok, const char* what) {
    if (!ok) throw std::runtime_error(what);
}

template<class Error = std::invalid_argument, class Fn> void reject(Fn op) {
    try { op(); } catch (const Error&) { return; }
    throw std::runtime_error("invalid float64 input accepted");
}

U64 get(const Bytes& b, std::size_t offset, unsigned size = 4) {
    U64 value = 0;
    while (size) value = 256 * value + b.at(offset + --size);
    return value;
}

void layout() {
    const Bytes expected{
        'R','I','F','F', 74,0,0,0, 'W','A','V','E',
        'f','m','t',' ', 18,0,0,0, 3,0,1,0, 0x80,0xbb,0,0,
        0,0xdc,5,0, 8,0,64,0, 0,0,
        'f','a','c','t', 4,0,0,0, 3,0,0,0,
        'd','a','t','a', 24,0,0,0
    };
    check(float64_header(3, 48000) == expected, "mono RIFF layout");
    // Keep RF64 while patching a shorter trailing cue chunk. Data length
    // excludes metadata and ds64 / fact counts are frames per channel.
    const Bytes forced{
        'R','F','6','4', 255,255,255,255, 'W','A','V','E',
        'd','s','6','4', 28,0,0,0, 170,0,0,0,0,0,0,0, 48,0,0,0,0,0,0,0,
        3,0,0,0,0,0,0,0, 0,0,0,0,
        'f','m','t',' ', 18,0,0,0, 3,0,2,0, 0x44,0xac,0,0,
        0x40,0xc4,10,0, 16,0,64,0, 0,0,
        'f','a','c','t', 4,0,0,0, 3,0,0,0,
        'd','a','t','a', 255,255,255,255
    };
    check(float64_header(3, 44100, 2, 36, true) == forced, "stereo forced RF64 layout");
    for (const auto n : {max32 - 1, max32, max32 + 1, max32 + 4096}) {
        const auto rf64 = float64_header(n, 1, 2);
        check(rf64.size() == 94 && get(rf64, 20, 8) == 86 + 16 * n && get(rf64, 28, 8) == 16 * n &&
              get(rf64, 36, 8) == n && get(rf64, 82) == std::min(n, max32), "fact saturation");
    }
}

void invalid_plan(U64 n, unsigned rate, unsigned channels, U64 trailing = 0) {
    const auto plan = plan_float64(n, rate, channels, trailing);
    check(!plan.fits && !plan.rf64 && !plan.data_bytes && !plan.file_bytes, "invalid WAV plan");
    reject([&] { float64_header(n, rate, channels, trailing); });
}

void limits() {
    for (unsigned c : {1u, 2u}) {
        const unsigned stride = 8 * c;
        const auto rate = static_cast<unsigned>(max32 / stride);
        check(get(float64_header(1, rate, c), 28) == U64{rate} * stride, "max byte rate");
        invalid_plan(1, rate + 1, c);
        invalid_plan(1, 0, c);
        invalid_plan(0, 1, c);
        invalid_plan(std::numeric_limits<U64>::max(), 1, c);
        invalid_plan(1, 1, c, std::numeric_limits<U64>::max());
        for (const U64 trailing : {0u, 36u, 60u, 1572876u}) {
            const U64 last = (max32 - 50 - trailing) / stride;
            const auto riff = plan_float64(last, rate, c, trailing);
            const auto wide = plan_float64(last + 1, rate, c, trailing);
            check(riff.fits && !riff.rf64 && riff.data_bytes == last * stride &&
                  riff.file_bytes == 58 + trailing + riff.data_bytes, "last RIFF plan");
            check(wide.fits && wide.rf64 && wide.data_bytes == (last + 1) * stride &&
                  wide.file_bytes == 94 + trailing + wide.data_bytes, "first RF64 plan");
            const auto a = float64_header(last, rate, c, trailing);
            const auto b = float64_header(last + 1, rate, c, trailing);
            check(a.size() == 58 && get(a, 4) == riff.file_bytes - 8 &&
                  get(a, 46) == last && get(a, 54) == riff.data_bytes, "last RIFF header");
            check(b.size() == 94 && get(b, 4) == max32 && get(b, 20, 8) == wide.file_bytes - 8 &&
                  get(b, 28, 8) == wide.data_bytes && get(b, 36, 8) == last + 1 &&
                  get(b, 82) == last + 1 && get(b, 90) == max32, "first RF64 header");
            const U64 cap = (max_file - 94 - trailing) / stride;
            const auto largest = plan_float64(cap, rate, c, trailing);
            check(largest.fits && largest.rf64 && largest.file_bytes <= max_file &&
                  max_file - largest.file_bytes < stride, "signed file length");
            invalid_plan(cap + 1, rate, c, trailing);
        }
        const auto last_plain = (max32 - 50) / stride;
        check(!plan_float64(last_plain, 1, c).rf64 && plan_float64(last_plain, 1, c, 36).rf64,
              "cue payload forces RF64");
    }
    for (unsigned c : {0u, 3u, 65536u, 0xffffffffu}) invalid_plan(1, 1, c);
}

void encoding() {
    const auto tiny = std::numeric_limits<double>::denorm_min();
    const std::vector<double> known{-1., -0., 0., -tiny, tiny, .5, 1.};
    const Bytes literal{
        0,0,0,0,0,0,0xf0,0xbf, 0,0,0,0,0,0,0,0x80, 0,0,0,0,0,0,0,0,
        1,0,0,0,0,0,0,0x80, 1,0,0,0,0,0,0,0,
        0,0,0,0,0,0,0xe0,0x3f, 0,0,0,0,0,0,0xf0,0x3f
    };
    Bytes output(8 * known.size());
    encode_float64(known.data(), known.size(), output.data());
    check(output == literal, "signed zero, subnormal or endpoint bytes");

    std::mt19937_64 gen(214);
    std::vector<double> samples(65537);
    std::vector<U64> bits(samples.size());
    output.assign(samples.size() * 8 + 2, 73);
    for (std::size_t i = 0; i < samples.size(); ++i) {
        bits[i] = (gen() % 0x3ff0000000000001ULL) | (gen() & (U64{1} << 63));
        std::memcpy(&samples[i], &bits[i], sizeof(double));
    }
    for (std::size_t i = 0; i < samples.size(); i += 257) {
        const auto n = std::min<std::size_t>(257, samples.size() - i);
        encode_float64(samples.data() + i, n, output.data() + 1 + 8 * i);
    }
    check(output.front() == 73 && output.back() == 73, "buffer bound");
    for (std::size_t i = 0; i < bits.size(); ++i) {
        check(get(output, 1 + 8 * i, 8) == bits[i], "binary64 sample bits changed");
    }
}

void invalid_samples() {
    encode_float64(nullptr, 0, nullptr);
    double input[]{.25, .125, 0.};
    Bytes bytes(24, 47);
    reject([&] { encode_float64(nullptr, 1, bytes.data()); });
    reject([&] { encode_float64(input, 1, nullptr); });
    const auto n = std::numeric_limits<std::size_t>::max() / 8 + 1;
    reject<std::length_error>([&] { encode_float64(input, n, bytes.data()); });
    std::feclearexcept(FE_ALL_EXCEPT);
    for (U64 magnitude : {0x3ff0000000000001ULL, 0x7fefffffffffffffULL, 0x7ff0000000000000ULL,
                          0x7ff0000000000001ULL, 0x7ff8000000000000ULL}) {
        for (unsigned sign : {0u, 1u}) {
            const auto raw = magnitude | (U64{sign} << 63);
            std::memcpy(&input[2], &raw, sizeof raw);
            reject([&] { encode_float64(input, 3, bytes.data()); });
            check(bytes == Bytes(24, 47), "invalid block partially encoded");
        }
    }
    check(!std::fetestexcept(FE_INVALID), "evaluated signaling NaN");
}
}  // namespace

int main() {
    layout();
    limits();
    encoding();
    invalid_samples();
    std::cout << "IEEE binary64 WAV writer tests passed\n";
}
