#include "matrix.hpp"

#include <algorithm>
#include <cfenv>
#include <cstring>
#include <iostream>
#include <iterator>
#include <limits>
#include <random>
#include <stdexcept>
#include <string>
#include <vector>

namespace {
using namespace sweepglass;
using U64 = std::uint64_t;
using Complex = std::complex<double>;
using Bytes = std::vector<unsigned char>;
constexpr auto real = MatrixType::amplitude;
constexpr auto phasor = MatrixType::phasor;
constexpr U64 limit = std::numeric_limits<std::int64_t>::max();

void check(bool ok, const char* what) {
    if (!ok) throw std::runtime_error(what);
}

template<class Error, class Fn> void reject(Fn op) {
    try { op(); } catch (const Error&) { return; }
    throw std::runtime_error("invalid matrix operation accepted");
}

void invalid(U64 frames, unsigned bins, MatrixType type) {
    const auto p = plan_matrix(frames, bins, type);
    check(!p.fits && p.file_bytes == 0, "invalid matrix plan");
    reject<std::invalid_argument>([&] { matrix_header(frames, bins, type); });
}

void verify(U64 frames, unsigned bins, MatrixType type) {
    const auto plan = plan_matrix(frames, bins, type);
    const auto header = matrix_header(frames, bins, type);
    const unsigned bytes = type == real ? 8 : 16;
    check(plan.fits && plan.file_bytes == 128 + frames * bins * bytes, "wrong file length");
    const unsigned char magic[]{0x93, 'N', 'U', 'M', 'P', 'Y', 1, 0};
    check(std::equal(std::begin(magic), std::end(magic), header.begin()), "NPY version or magic");
    const auto length = header[8] + 256u * header[9];
    check(length == 118 && length + 10 == header.size() && header.size() % 64 == 0,
          "header length or alignment");
    const std::string text(header.begin() + 10, header.end());
    const auto dictionary_end = text.find('}');
    check(text.back() == '\n' && dictionary_end < text.size() - 1, "dictionary terminator");
    check(text.find_first_not_of(' ', dictionary_end + 1) == text.size() - 1, "invalid padding");
    check(text.find(type == real ? "'descr': '<f8'" : "'descr': '<c16'") != std::string::npos,
          "little-endian dtype");
    check(text.find("'fortran_order': False") != std::string::npos, "matrix must be C-order");
    const auto shape = "'shape': (" + std::to_string(frames) + ", " + std::to_string(bins) + ")";
    check(text.find(shape) != std::string::npos, "two-dimensional frame and bin shape");
}

void vectors() {
    for (auto type : {VectorType::bytes, VectorType::bins, VectorType::samples, VectorType::values}) {
        const unsigned width = type == VectorType::bytes ? 1 : type == VectorType::bins ? 4 : 8;
        const U64 count = (limit - 128) / width;
        const auto data = vector_header(count, type);
        const std::string text(data.begin(), data.end());
        check(text.find("'shape': (" + std::to_string(count) + ",)") != std::string::npos,
              "invalid vector shape");
        reject<std::invalid_argument>([=] { vector_header(0, type); });
        reject<std::invalid_argument>([=] { vector_header(count + 1, type); });
    }
}

void plans() {
    for (auto type : {real, phasor}) {
        invalid(0, 1, type);
        invalid(1, 0, type);
        invalid(1, 32770, type);
        invalid(1, std::numeric_limits<unsigned>::max(), type);
        for (unsigned bins : {1u, 2u, 17u, 1025u, 32769u}) {
            const auto stride = bins * (type == real ? 8u : 16u);
            const auto last = (limit - 128) / stride;
            verify(1, bins, type);
            verify(19, bins, type);
            verify(last, bins, type);
            check(limit - plan_matrix(last, bins, type).file_bytes < stride, "not largest shape");
            invalid(last + 1, bins, type);
            invalid(std::numeric_limits<U64>::max(), bins, type);
        }
    }
    invalid(1, 1, static_cast<MatrixType>(42));
}

void literals() {
    const auto tiny = std::numeric_limits<double>::denorm_min();
    const double samples[]{1., -.5, -0., tiny, -tiny, 2.};
    const Complex pairs[]{{1., -.5}, {-0., tiny}, {-tiny, 2.}};
    const Bytes expected{
        0,0,0,0,0,0,0xf0,0x3f, 0,0,0,0,0,0,0xe0,0xbf,
        0,0,0,0,0,0,0,0x80, 1,0,0,0,0,0,0,0,
        1,0,0,0,0,0,0,0x80, 0,0,0,0,0,0,0,0x40
    };
    Bytes output(48);
    encode_matrix(samples, 6, output.data());
    check(output == expected, "real little-endian bytes");
    std::fill(output.begin(), output.end(), 0);
    encode_matrix(pairs, 3, output.data());
    check(output == expected, "complex interleaving");
}

template<class Value> void bounds() {
    const Value sample{};
    const Value* null = nullptr;
    encode_matrix(null, 0, nullptr);
    Bytes out(16, 42);
    reject<std::invalid_argument>([&] { encode_matrix(null, 1, out.data()); });
    reject<std::invalid_argument>([&] { encode_matrix(&sample, 1, nullptr); });
    const auto n = std::numeric_limits<std::size_t>::max() / sizeof(Value) + 1;
    reject<std::length_error>([&] { encode_matrix(&sample, n, out.data()); });
    check(out == Bytes(16, 42), "invalid call touched output");
}

void random_words() {
    // 3 rows with 32769 bins, encoded in uneven blocks that cross rows.
    constexpr std::size_t elements = 3 * 32769;
    std::vector<Complex> input(elements);
    std::vector<U64> words(elements * 2);
    std::mt19937_64 generator(4073);
    for (auto& word : words) word = generator();
    words.front() = 0x7ff0000000000001ULL;  // Preserve signaling NaN payloads too.
    std::memcpy(reinterpret_cast<double*>(input.data()), words.data(), words.size() * 8);
    Bytes bytes(16 * elements + 2, 57);
    std::feclearexcept(FE_ALL_EXCEPT);
    for (std::size_t i = 0; i < elements; i += 129) {
        encode_matrix(input.data() + i, std::min<std::size_t>(129, elements - i),
                      bytes.data() + 1 + 16 * i);
    }
    check(!std::fetestexcept(FE_INVALID), "matrix encoding evaluated NaN");
    check(bytes.front() == 57 && bytes.back() == 57, "unaligned output overrun");
    for (std::size_t i = 0; i < words.size(); ++i) {
        U64 value = 0;
        for (unsigned j = 8; j > 0; --j) value = value * 256 + bytes[8 * i + j];
        check(value == words[i], "matrix payload bit loss");
    }
}
}  // namespace

int main() {
    plans();
    vectors();
    literals();
    bounds<double>();
    bounds<Complex>();
    random_words();
    std::cout << "NPY matrix tests passed\n";
}
