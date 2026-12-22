#pragma once

#include <cstdint>

namespace sweepglass {

template<unsigned Bytes>
void put_little(unsigned char* out, std::uint64_t value) {
    static_assert(Bytes > 0 && Bytes <= 8);
    for (unsigned i = 0; i < Bytes; ++i) out[i] = static_cast<unsigned char>(value >> (8 * i));
}

}  // namespace sweepglass
