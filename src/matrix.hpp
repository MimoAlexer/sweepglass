#pragma once

#include <array>
#include <complex>
#include <cstddef>
#include <cstdint>

namespace sweepglass {

enum class MatrixType { amplitude, phasor };
enum class VectorType { bytes, bins, samples, values };

struct MatrixPlan {
    bool fits;
    std::uint64_t file_bytes;  // Includes the NPY header, zero if unsupported.
};

MatrixPlan plan_matrix(std::uint64_t frames, unsigned bins, MatrixType type);
std::array<unsigned char, 128> matrix_header(std::uint64_t frames, unsigned bins, MatrixType type);

std::array<unsigned char, 128> vector_header(std::uint64_t length, VectorType type);

// Encode count elements in order, preserving their IEEE representations.
// Supply disjoint buffers with 8 (real) or 16 (complex) bytes of output
// per element. No buffers are required for count zero.
void encode_matrix(const double* data, std::size_t count, unsigned char* target);
void encode_matrix(const std::complex<double>* data, std::size_t count, unsigned char* target);

}  // namespace sweepglass
