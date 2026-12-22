#pragma once

#include "audio_writer.hpp"

#include <algorithm>
#include <cstddef>
#include <stdexcept>
#include <vector>

namespace sweepglass {

// The caller owns and finishes the binary64 writers. The optional stereo
// stream receives reference L and input R. The optional mono stream receives
// half the signed difference, which fits [-1,1] even at opposite full scale.
class ComparisonAudio {
public:
    ComparisonAudio(AudioWriter* pair, AudioWriter* difference)
        : pair_(pair), difference_(difference) {
        if (!pair && !difference) throw std::invalid_argument("missing comparison audio output");
        if (pair == difference) throw std::invalid_argument("comparison audio outputs must be distinct");
        buffer_.resize(8192);  // One 64 KiB block, reused across both writers.
    }

    void write(const double* reference, const double* input, std::size_t count) {
        if (count && (!reference || !input)) throw std::invalid_argument("missing comparison samples");
        const auto capacity = pair_ ? buffer_.size() / 2 : buffer_.size();
        while (count) {
            const auto n = std::min(count, capacity);
            if (pair_) {
                for (std::size_t i = 0; i < n; ++i) {
                    buffer_[2 * i] = reference[i];
                    buffer_[2 * i + 1] = input[i];
                }
                pair_->write(buffer_.data(), n);
            }
            if (difference_) {
                // Subtract first. Halving each operand would lose the
                // difference of opposite minimum subnormals.
                for (std::size_t i = 0; i < n; ++i) {
                    buffer_[i] = (input[i] - reference[i]) * 0.5;
                }
                difference_->write(buffer_.data(), n);
            }
            input += n;
            reference += n;
            count -= n;
        }
    }

private:
    AudioWriter* pair_;
    AudioWriter* difference_;
    std::vector<double> buffer_;
};

}  // namespace sweepglass
