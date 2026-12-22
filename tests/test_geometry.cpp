#include "geometry.hpp"
#include "image.hpp"

#include <cstdint>
#include <iostream>
#include <stdexcept>

using namespace sweepglass;

namespace {

void require(bool condition) {
    if (!condition) throw std::runtime_error("geometry reference mismatch");
}

}  // namespace

int main() {
    try {
        constexpr std::uint64_t large = 9223372036854775807ULL;
        require(count_product(0, 32769) == "0");
        require(count_product(large, 32769) == "302240678275694148419583");
        require(count_product(large, 16385) == "151124950823865501597695");
        require(count_product(4294967296ULL, 9) == "38654705664");
        require(count_product(1000000001ULL, 2) == "2000000002");
        require(count_product(large, 0) == "0");
        require(!ImagePlan{large, 32769}.fits());
        require(!ImagePlan{1ULL << 63, 2}.fits());
        require(ImagePlan{1048576ULL, 128}.fits());
        require(!ImagePlan{1048576ULL, 129}.fits());
        require(tick_index(0, 0, 0) == 0);
        require(tick_index(large, 5, 6) == 7686143364045646506ULL);
        require(tick_index(large, 6, 6) == large);

        // Reference integers were calculated with arbitrary precision. The
        // cases straddle exact column boundaries for both starts and centers.
        struct Reference {
            std::uint64_t frames;
            unsigned width;
            std::uint64_t frame;
            unsigned start, center;
        };
        constexpr Reference cases[] = {
            {9223372036854775807ULL, 1048576, 1085930460149710847ULL, 123455, 123455},
            {9223372036854775807ULL, 1048576, 1085930460149710848ULL, 123456, 123456},
            {9223372036854775807ULL, 1048576, 9223372036854775806ULL, 1048575, 1048575},
            {9223372036854775807ULL, 1152, 7694149763383194054ULL, 960, 961},
            {9223372036854775807ULL, 1152, 7694149763383194055ULL, 961, 961},
            {9223372036854775807ULL, 1152, 9223372036854775806ULL, 1151, 1151},
            {9223372036854775670ULL, 263, 6522993151539879371ULL, 185, 186},
            {9223372036854775670ULL, 263, 6522993151539879372ULL, 186, 186},
            {9223372036854775670ULL, 263, 9223372036854775669ULL, 262, 262},
            {36028797018963968ULL, 1152, 22236523160141823ULL, 710, 710},
            {36028797018963968ULL, 1152, 22236523160141824ULL, 711, 711},
            {36028797018963968ULL, 1152, 36028797018963967ULL, 1151, 1151},
            {70368744177667ULL, 1048576, 70368677068802ULL, 1048574, 1048574},
            {70368744177667ULL, 1048576, 70368677068803ULL, 1048575, 1048575},
            {70368744177667ULL, 1048576, 70368744177666ULL, 1048575, 1048575},
        };
        for (const auto& c : cases) {
            require(plot_column(c.frame, c.width, c.frames, false) == c.start);
            require(plot_column(c.frame, c.width, c.frames, true) == c.center);
        }
        // Scaling all counts by an odd integer preserves the frame start
        // location. Choosing the central duplicate also preserves its center.
        constexpr std::uint64_t scale = (1ULL << 48) + 1;
        for (unsigned n : {1, 2, 7, 31, 233, 5003}) {
            for (unsigned width : {1, 2, 3, 37, 1152, 1048576}) {
                for (std::uint64_t j = 0; j < n; ++j) {
                    const auto left = j * width / n;
                    const auto center = (2 * j + 1) * width / (2 * n);
                    require(plot_column(j, width, n, false) == left);
                    require(plot_column(j, width, n, true) == center);
                    require(plot_column(j * scale, width, n * scale, false) == left);
                    require(plot_column(j * scale + scale / 2, width, n * scale, true) == center);
                }
            }
        }
        std::cout << "Large recording geometry tests passed\n";
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
