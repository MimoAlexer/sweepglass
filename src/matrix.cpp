#include "matrix.hpp"

#include <cstring>
#include <limits>
#include <stdexcept>
#include <string>

namespace sweepglass {
namespace {

constexpr std::size_t header_bytes = 128;
constexpr std::uint64_t max_file = std::numeric_limits<std::int64_t>::max();
static_assert(sizeof(double) == 8 && sizeof(std::uint64_t) == 8 &&
              std::numeric_limits<double>::is_iec559 && std::numeric_limits<double>::digits == 53,
              "matrix output requires IEEE binary64");

}  // namespace

MatrixPlan plan_matrix(std::uint64_t frames, unsigned bins, MatrixType type) {
    if (!frames || !bins || bins > 32769 ||
        (type != MatrixType::amplitude && type != MatrixType::phasor)) return {};
    const std::uint64_t stride = bins * (type == MatrixType::amplitude ? 8u : 16u);
    if (frames > (max_file - header_bytes) / stride) return {};
    return {true, header_bytes + frames * stride};
}

namespace {

std::array<unsigned char, 128> make_header(const char* dtype, const std::string& shape) {
    // NPY 1.0 stores the little-endian length of the padded dictionary,
    // including its final newline, after the six magic and two version bytes.
    constexpr unsigned char prefix[]{0x93, 'N', 'U', 'M', 'P', 'Y', 1, 0, 118, 0};
    const auto dict = std::string("{'descr': '") + dtype +
        "', 'fortran_order': False, 'shape': (" + shape + "), }";
    std::array<unsigned char, header_bytes> header;
    if (sizeof prefix + dict.size() >= header.size()) throw std::logic_error("NPY header too long");
    header.fill(' ');
    std::memcpy(header.data(), prefix, sizeof prefix);
    std::memcpy(header.data() + sizeof prefix, dict.data(), dict.size());
    header.back() = '\n';
    return header;
}

}  // namespace

std::array<unsigned char, 128> matrix_header(std::uint64_t frames, unsigned bins, MatrixType type) {
    if (!plan_matrix(frames, bins, type).fits) throw std::invalid_argument("invalid NPY matrix size or type");
    return make_header(type == MatrixType::amplitude ? "<f8" : "<c16",
                       std::to_string(frames) + ", " + std::to_string(bins));
}

std::array<unsigned char, 128> vector_header(std::uint64_t length, VectorType type) {
    const auto build = [length](const char* dtype, unsigned width) {
        if (!length || length > (max_file - header_bytes) / width) {
            throw std::invalid_argument("invalid NPY vector length");
        }
        return make_header(dtype, std::to_string(length) + ",");
    };
    switch (type) {
    case VectorType::bytes:   return build("|u1", 1);
    case VectorType::bins:    return build("<u4", 4);
    case VectorType::samples: return build("<u8", 8);
    case VectorType::values:  return build("<f8", 8);
    }
    throw std::invalid_argument("unknown NPY vector type");
}

void encode_matrix(const double* data, std::size_t count, unsigned char* target) {
    if (!count) return;
    if (!data || !target) throw std::invalid_argument("missing NPY matrix buffer");
    if (count > std::numeric_limits<std::size_t>::max() / 8) {
        throw std::length_error("NPY matrix buffer size overflow");
    }
    // A single unaligned-safe copy suffices on little-endian hosts.
    constexpr std::uint64_t marker = 0x0706050403020100ULL;
    if (std::memcmp(&marker, "\0\1\2\3\4\5\6\7", 8) == 0) {
        std::memcpy(target, data, count * 8);
        return;
    }
    for (std::size_t i = 0; i < count; ++i) {
        std::uint64_t word;
        std::memcpy(&word, data + i, 8);
        for (unsigned j = 0; j < 8; ++j) target[8 * i + j] = static_cast<unsigned char>(word >> (8 * j));
    }
}

void encode_matrix(const std::complex<double>* data, std::size_t count, unsigned char* target) {
    if (count > std::numeric_limits<std::size_t>::max() / 16) {
        throw std::length_error("NPY complex matrix buffer size overflow");
    }
    // C++ guarantees array-oriented access to complex<T> as alternating
    // real and imaginary T elements, the same ordering used by NumPy.
    encode_matrix(reinterpret_cast<const double*>(data), count * 2, target);
}

}  // namespace sweepglass
