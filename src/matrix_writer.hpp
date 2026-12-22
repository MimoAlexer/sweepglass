#pragma once

#include "matrix.hpp"
#include "output.hpp"
#include "selection.hpp"
#include "spectral_archive.hpp"
#include <optional>

#include <complex>
#include <stdexcept>
#include <vector>

namespace sweepglass {

// All array outputs share one row buffer. The FFT already supplies amplitudes and
// can retain the normalized phasors from the very same transform.
class MatrixFiles {
public:
    MatrixFiles(OutputSet& out, const Options& opts, const Selection& region, unsigned rate)
        : first_(region.first_bin), bins_(region.bins()), remaining_(region.frames) {
        const auto start = [&](const std::filesystem::path& path, MatrixType type, const char* flag) {
            if (path.empty()) return static_cast<Output*>(nullptr);
            if (!plan_matrix(remaining_, bins_, type).fits) {
                throw UsageError(std::string(flag) + " exceeds the file size limit. Select a shorter interval or fewer bins.");
            }
            auto* file = out.open(path);
            const auto header = matrix_header(remaining_, bins_, type);
            file->write(header.data(), header.size());
            return file;
        };
        amplitude_ = start(opts.matrix, MatrixType::amplitude, "--matrix");
        phasors_ = start(opts.complex_matrix, MatrixType::phasor, "--complex-matrix");
        if (!opts.npz.empty()) {
            if (!plan_matrix(remaining_, bins_, MatrixType::phasor).fits) {
                throw UsageError("--npz spectrum exceeds the NPY size limit. Select a shorter interval or fewer bins.");
            }
            archive_.emplace(*out.open(opts.npz), opts, region, rate);
        }
        if (active()) row_.resize(bins_ * (complex() ? 16 : 8));
    }

    bool active() const { return amplitude_ || complex(); }
    bool complex() const { return phasors_ || archive_; }

    void write(const std::vector<double>& amplitudes,
               const std::vector<std::complex<double>>& coefficients) {
        if (!remaining_ || first_ + bins_ > amplitudes.size() ||
            (complex() && first_ + bins_ > coefficients.size())) {
            throw std::logic_error("inconsistent matrix dimensions");
        }
        if (amplitude_) {
            encode_matrix(amplitudes.data() + first_, bins_, row_.data());
            amplitude_->write(row_.data(), 8 * bins_);
        }
        if (complex()) {
            encode_matrix(coefficients.data() + first_, bins_, row_.data());
            if (phasors_) phasors_->write(row_.data(), 16 * bins_);
            if (archive_) archive_->append(row_.data(), 16 * bins_);
        }
        --remaining_;
    }

    void finish() {
        if (active() && remaining_) throw std::logic_error("incomplete matrix output");
        if (archive_) archive_->finish();
    }

private:
    unsigned first_, bins_;
    std::uint64_t remaining_;
    Output* amplitude_ = nullptr;
    Output* phasors_ = nullptr;
    std::vector<unsigned char> row_;
    std::optional<SpectralArchive> archive_;
};

}  // namespace sweepglass
