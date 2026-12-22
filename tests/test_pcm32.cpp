#include "pcm32.hpp"

#include <algorithm>
#include <cmath>
#include <iostream>
#include <limits>
#include <random>
#include <stdexcept>

namespace {

using sweepglass::encode_pcm32;
using sweepglass::pcm32_header;
using sweepglass::plan_audio;
using Bytes = std::vector<unsigned char>;
using Count = std::uint64_t;

void check(bool pass, const char* message) {
    if (!pass) throw std::runtime_error(message);
}

template<class Error, class Function>
void rejects(Function fn) {
    try {
        fn();
    } catch (const Error&) {
        return;
    }
    throw std::runtime_error("invalid PCM32 input accepted");
}

Count read(const Bytes& bytes, std::size_t pos, unsigned n = 4) {
    Count result = 0;
    while (n) result = (result << 8) | bytes.at(pos + --n);
    return result;
}

void check_headers() {
    const Bytes riff = {
        'R','I','F','F', 0x2c,0,0,0, 'W','A','V','E',
        'f','m','t',' ', 16,0,0,0, 1,0,1,0, 0x80,0xbb,0,0,
        0,0xee,2,0, 4,0,32,0, 'd','a','t','a', 8,0,0,0
    };
    check(pcm32_header(2, 48000) == riff, "RIFF header bytes");
    constexpr Count first_wide = 1073741815;
    const auto last = plan_audio(first_wide - 1, 44100);
    check(last.fits && !last.rf64 && last.data_bytes == 0xffffffd8ULL &&
          last.file_bytes == 0x100000004ULL, "last RIFF file");
    const auto header = pcm32_header(first_wide - 1, 44100);
    check(header.size() == 44 && read(header, 4) == 0xfffffffc &&
          read(header, 40) == 0xffffffd8, "last RIFF chunk sizes");

    const auto first = plan_audio(first_wide, 44100);
    check(first.fits && first.rf64 && first.data_bytes == 0xffffffdcULL &&
          first.file_bytes == 0x10000002cULL, "first RF64 file");
    const Bytes rf64 = {
        'R','F','6','4', 255,255,255,255, 'W','A','V','E',
        'd','s','6','4', 28,0,0,0,
        0x24,0,0,0,1,0,0,0, 0xdc,255,255,255,0,0,0,0,
        0xf7,255,255,0x3f,0,0,0,0, 0,0,0,0,
        'f','m','t',' ', 16,0,0,0, 1,0,1,0, 0x44,0xac,0,0,
        0x10,0xb1,2,0, 4,0,32,0, 'd','a','t','a', 255,255,255,255
    };
    check(pcm32_header(first_wide, 44100) == rf64, "RF64 header bytes");
}

void check_stereo() {
    const auto small = pcm32_header(5, 48000, 2);
    check(small.size() == 44 && read(small, 4) == 76 && read(small, 22, 2) == 2 &&
          read(small, 28) == 384000 && read(small, 32, 2) == 8 && read(small, 40) == 40,
          "stereo RIFF header fields");
    constexpr Count last = (0xffffffffULL - 36) / 8;
    check(!plan_audio(last, 1, 2).rf64 && plan_audio(last + 1, 1, 2).rf64,
          "stereo RIFF to RF64 boundary");
    const auto wide = pcm32_header(last + 1, 44100, 2);
    check(wide.size() == 80 && read(wide, 20, 8) == 72 + (last + 1) * 8 &&
          read(wide, 28, 8) == (last + 1) * 8 && read(wide, 36, 8) == last + 1 &&
          read(wide, 58, 2) == 2 && read(wide, 64) == 352800 && read(wide, 68, 2) == 8,
          "RF64 stereo uses frame count and eight bytes per pair");
    constexpr Count maximum = (0x7fffffffffffffffULL - 80) / 8;
    check(plan_audio(maximum, 536870911, 2).fits && !plan_audio(maximum + 1, 1, 2).fits &&
          !plan_audio(1, 536870912, 2).fits, "stereo size and byte rate bounds");
    for (unsigned invalid : {0u, 3u, 65535u, 0xffffffffu}) {
        check(!plan_audio(10, 1, invalid).fits, "unsupported channel count");
        rejects<std::invalid_argument>([&] { pcm32_header(10, 1, invalid); });
    }
}

void check_trailing_chunks() {
    constexpr Count cap = 0x7fffffffffffffffULL;
    for (unsigned channels : {1u, 2u}) {
        const Count stride = 4 * channels;
        for (Count bytes : {36u, 60u, 1572876u}) {
            const Count last = (0xffffffffULL - 36 - bytes) / stride;
            const auto riff = pcm32_header(last, 48000, channels, bytes);
            const auto rf64 = pcm32_header(last + 1, 48000, channels, bytes);
            const auto plan = plan_audio(last + 1, 48000, channels, bytes);
            check(riff.size() == 44 && read(riff, 4) == 36 + last * stride + bytes &&
                  read(riff, 40) == last * stride, "RIFF with trailing cues");
            check(plan.rf64 && plan.fits && plan.data_bytes == (last + 1) * stride &&
                  plan.file_bytes == plan.data_bytes + 80 + bytes, "RF64 cue boundary");
            check(rf64.size() == 80 && read(rf64, 20, 8) == plan.file_bytes - 8 &&
                  read(rf64, 28, 8) == plan.data_bytes && read(rf64, 36, 8) == last + 1,
                  "RF64 ds64 excludes trailing chunk from PCM data");
            const auto maximum = (cap - 80 - bytes) / stride;
            check(plan_audio(maximum, 1, channels, bytes).fits &&
                  !plan_audio(maximum + 1, 1, channels, bytes).fits, "signed size with cues");
        }
    }
    const auto forced = pcm32_header(13, 8000, 2, 36, true);
    check(forced.size() == 80 && read(forced, 20, 8) == 72 + 104 + 36 &&
          read(forced, 28, 8) == 104 && read(forced, 36, 8) == 13 &&
          read(forced, 76) == 0xffffffffu, "RF64 remains wide when finalizing a short cue table");
    for (Count bytes : {cap - 79, cap, std::numeric_limits<Count>::max()}) {
        check(!plan_audio(1, 1, 1, bytes).fits, "oversized trailing chunk");
        rejects<std::invalid_argument>([&] { pcm32_header(1, 1, 1, bytes); });
    }
}

void check_limits() {
    constexpr unsigned max_rate = 1073741823;
    constexpr Count max_samples = 0x1fffffffffffffebULL;
    const auto a = plan_audio(max_samples, max_rate);
    check(a.fits && a.rf64 && a.data_bytes == 0x7fffffffffffffacULL &&
          a.file_bytes == 0x7ffffffffffffffcULL, "signed seek limit");
    const auto h = pcm32_header(max_samples, max_rate);
    check(h.size() == 80 && read(h, 20, 8) == a.file_bytes - 8 &&
          read(h, 28, 8) == a.data_bytes && read(h, 36, 8) == max_samples &&
          read(h, 60) == max_rate && read(h, 64) == 0xfffffffc, "64-bit fields");
    const auto invalid = [](Count samples, unsigned rate) {
        const auto plan = plan_audio(samples, rate);
        check(!plan.fits && !plan.rf64 && !plan.file_bytes && !plan.data_bytes,
              "unsupported plan must be empty");
        rejects<std::invalid_argument>([&] { pcm32_header(samples, rate); });
    };
    invalid(0, 1);
    invalid(1, 0);
    invalid(1, max_rate + 1);
    invalid(1, std::numeric_limits<unsigned>::max());
    invalid(max_samples + 1, 1);
    invalid(std::numeric_limits<Count>::max(), 1);
}

void check_quantization() {
    constexpr double lsb = 1.0 / 2147483648.0;
    const double below = std::nextafter(lsb / 2, 0.0);
    const std::vector<double> samples{
        -1., -0.5, -1.5 * lsb, -0.5 * lsb, -below, -0., 0., below,
        0.5 * lsb, 1.5 * lsb, 0.5, 1. - lsb, 1. - 0.5 * lsb, 1.,
        -1. + 0.5 * lsb, -1. + 1.5 * lsb
    };
    const Bytes expected{
        0,0,0,128, 0,0,0,192, 254,255,255,255, 255,255,255,255,
        0,0,0,0, 0,0,0,0, 0,0,0,0, 0,0,0,0,
        1,0,0,0, 2,0,0,0, 0,0,0,64, 255,255,255,127,
        255,255,255,127, 255,255,255,127, 0,0,0,128, 1,0,0,128
    };
    Bytes out(4 * samples.size() + 2, 0xa5);
    encode_pcm32(samples.data(), samples.size(), out.data() + 1);
    check(out.front() == 0xa5 && out.back() == 0xa5, "write outside output buffer");
    check(std::equal(out.begin() + 1, out.end() - 1, expected.begin(), expected.end()),
          "little-endian PCM, saturation and half-count rounding");

    // Encode unwindowed PCM32 in uneven chunks and recover every original bit.
    std::mt19937 rng(817);
    std::vector<double> decoded(65537);
    std::vector<Count> codes(decoded.size());
    Bytes encoded(decoded.size() * 4);
    for (std::size_t i = 0; i < codes.size(); ++i) {
        codes[i] = rng();
        const double raw = static_cast<double>(codes[i]);
        decoded[i] = (codes[i] < 0x80000000 ? raw : raw - 4294967296.0) * lsb;
    }
    for (std::size_t i = 0; i < codes.size(); i += 257) {
        const auto n = std::min<std::size_t>(257, codes.size() - i);
        encode_pcm32(decoded.data() + i, n, encoded.data() + 4 * i);
    }
    for (std::size_t i = 0; i < codes.size(); ++i) {
        check(read(encoded, i * 4) == codes[i], "PCM32 bit preservation");
    }
}

void check_invalid_samples() {
    encode_pcm32(nullptr, 0, nullptr);
    const double zero = 0;
    Bytes out(8, 99);
    rejects<std::invalid_argument>([&] { encode_pcm32(nullptr, 1, out.data()); });
    rejects<std::invalid_argument>([&] { encode_pcm32(&zero, 1, nullptr); });
    rejects<std::length_error>([&] {
        encode_pcm32(&zero, std::numeric_limits<std::size_t>::max(), out.data());
    });
    for (double invalid : {std::nextafter(-1., -2.), std::nextafter(1., 2.),
                           std::numeric_limits<double>::quiet_NaN(),
                           std::numeric_limits<double>::infinity(),
                           -std::numeric_limits<double>::infinity()}) {
        const double input[]{0.25, invalid};
        rejects<std::invalid_argument>([&] { encode_pcm32(input, 2, out.data()); });
        check(out == Bytes(8, 99), "invalid block partially encoded");
    }
}

}  // namespace

int main() {
    try {
        check_headers();
        check_stereo();
        check_limits();
        check_trailing_chunks();
        check_quantization();
        check_invalid_samples();
        std::cout << "PCM32 tests passed (65537 random words, RIFF and RF64)\n";
    } catch (const std::exception& error) {
        std::cerr << "PCM32 test failed: " << error.what() << '\n';
        return 1;
    }
}
