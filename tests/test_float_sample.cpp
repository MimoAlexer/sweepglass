#include "float_sample.hpp"

#include <array>
#include <cfenv>
#include <cmath>
#include <iostream>
#include <random>
#include <stdexcept>

namespace {
using namespace sweepglass::float_sample;
using U64 = std::uint64_t;

void check(bool ok, const char* what) {
    if (!ok) throw std::runtime_error(what);
}

template<unsigned Bytes>
struct Format {
    static constexpr unsigned precision = Bytes == 4 ? 23 : 52;
    static constexpr unsigned bias = Bytes == 4 ? 127 : 1023;
    static constexpr unsigned special = 2 * bias + 1;
    static constexpr U64 unit = U64{1} << precision;
    static constexpr U64 sign = U64{1} << (Bytes * 8 - 1);
    static constexpr U64 infinity = U64{special} * unit;
    static constexpr U64 one = U64{bias} * unit;
    U64 checked = 0;

    void verify(U64 raw) {
        // Deliberately unaligned. The final byte is at the end of the
        // storage so ASan also checks the width of every load.
        alignas(8) std::array<unsigned char, Bytes + 1> buffer{};
        auto* p = buffer.data() + 1;
        for (unsigned i = 0; i < Bytes; ++i) p[i] = static_cast<unsigned char>(raw >> (8 * i));

        // Independent arithmetic oracle. Classify by exponent and fraction,
        // then build the signed value from its integer significand.
        const auto e = static_cast<unsigned>(raw / unit) & special;
        const auto fraction = raw % unit;
        const bool allowed = e < bias || (e == bias && fraction == 0);
        check(valid(p, Bytes) == allowed, "IEEE range classification");
        ++checked;
        if (!allowed) return;
        const auto significand = e ? unit + fraction : fraction;
        const int shift = static_cast<int>(e ? e : 1) - static_cast<int>(bias + precision);
        const double magnitude = std::ldexp(static_cast<double>(significand), shift);
        const double expected = (raw & sign) ? -magnitude : magnitude;
        const auto value = decode(p, Bytes);
        check(value == expected && std::signbit(value) == std::signbit(expected),
              "sample or zero sign changed");
        if constexpr (Bytes == 8) {
            U64 bits;
            std::memcpy(&bits, &value, sizeof bits);
            check(bits == raw, "binary64 bit loss");
        }
    }

    void both(U64 magnitude) {
        verify(magnitude);
        verify(magnitude | sign);
    }

    void families() {
        // Every exponent, all one-hot and one-clear significands, both signs.
        for (unsigned e = 0; e <= special; ++e) {
            const auto base = U64{e} * unit;
            both(base);
            both(base + unit - 1);
            for (unsigned j = 0; j < precision; ++j) {
                const auto bit = U64{1} << j;
                both(base + bit);
                both(base + unit - 1 - bit);
            }
        }
        // Consecutive codes on both sides of the important boundaries.
        for (U64 i = 0; i < 65536; ++i) {
            both(i);
            both(unit - 1 - i);
            both(unit + i);
            both(one - 1 - i);
            both(one + i);
            both(infinity - 1 - i);
            both(infinity + i);
            both(infinity + unit / 2 - 1 - i);
            both(infinity + unit / 2 + i);
        }
        std::mt19937_64 generator(10735 + Bytes);
        for (unsigned i = 0; i < 100000; ++i) {
            const U64 raw = generator();
            if constexpr (Bytes == 4) verify(raw & 0xffffffffu);
            else verify(raw);
        }
    }
};

void literal_bytes() {
    const unsigned char f32[] = {0x00, 0x00, 0x40, 0xbf};
    const unsigned char f64[] = {0x01, 0, 0, 0, 0, 0, 0xe0, 0x3f};
    check(valid(f32, 4) && decode(f32, 4) == -.75, "little-endian float32");
    check(valid(f64, 8) && decode(f64, 8) == std::nextafter(.5, 1.), "little-endian float64");
    for (unsigned width : {0u, 1u, 2u, 3u, 5u, 6u, 7u, 9u, 16u, 32u, 64u}) {
        check(!valid(f64, width), "unsupported sample width accepted");
    }
    check(!valid(nullptr, 4) && !valid(nullptr, 8), "null sample accepted");
}

}  // namespace

int main() {
    literal_bytes();
    Format<4> f32;
    Format<8> f64;
    std::feclearexcept(FE_ALL_EXCEPT);
    f32.families();
    f64.families();
    check(!std::fetestexcept(FE_INVALID), "validation evaluated an invalid floating value");
    std::cout << "IEEE sample words checked " << f32.checked << " binary32, "
              << f64.checked << " binary64\n";
}
