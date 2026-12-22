#include "bands.hpp"

#include <algorithm>
#include <array>
#include <cmath>
#include <iostream>
#include <limits>
#include <stdexcept>

namespace {

using sweepglass::OctaveBands;
using Values = std::vector<double>;
using Count = std::uint64_t;
constexpr unsigned frames = 6;

void check(bool pass, const char* message) {
    if (!pass) throw std::runtime_error(message);
}

void near(double actual, long double expected, const char* message) {
    check(std::abs(actual - expected) <= 2e-15L * std::abs(expected), message);
}

struct Layout {
    unsigned n, rate, first, last, window;
};

struct Reference {
    std::optional<int> index;
    unsigned first, last;
    std::array<Count, frames> power{};
};

// Step through explicit geometric boundaries without using a logarithm.
std::vector<Reference> reference(Layout p, unsigned divisions) {
    const auto upper = [divisions](int j) {
        return 1000 * std::pow(2.0L, (j + 0.5L) / divisions);
    };
    std::vector<Reference> rows;
    int index = -700;  // Below the 1 Hz / 65536 grid even at 24 bands per octave.
    auto edge = upper(index);
    for (unsigned k = p.first; k <= p.last; ++k) {
        if (!k) {
            rows.push_back({std::nullopt, 0, 0});
            continue;
        }
        const long double hz = static_cast<Count>(k) * p.rate / static_cast<long double>(p.n);
        while (hz >= edge) edge = upper(++index);
        if (rows.empty() || rows.back().index != index) rows.push_back({index, k, k});
        rows.back().last = k;
    }
    return rows;
}

void check_layout(Layout p, unsigned divisions) {
    OctaveBands bands(p.n, p.rate, p.first, p.last, p.window, divisions);
    auto rows = reference(p, divisions);
    check(bands.size() == rows.size() && !bands.frames(), "occupied rows before updates");
    Values input(p.n / 2 + 1);
    Count total = 0;
    for (unsigned f = 0; f < frames; ++f) {
        // Synthetic fixed-point amplitudes. The reference keeps the entire
        // sum of squares as an exact integer, independent of the Hann helper.
        for (auto& row : rows) {
            for (unsigned k = row.first; k <= row.last; ++k) {
                const Count code = f == 0 ? 0 : (k * 127u + (f % 4) * 419u + 3u) % 65536u;
                input[k] = static_cast<double>(code) / 65536;
                const auto power = code * code * (k == 0 || k == p.n / 2 ? 2 : 1);
                row.power[f] += power;
                total += power;
            }
        }
        bands.update(input);
    }
    check(bands.frames() == frames && bands.size() == rows.size(), "frame or group count");
    const auto window = p.window ? p.window : p.n;
    const long double factor = static_cast<long double>(window) / (3.0L * p.n * 65536 * 65536);
    long double integrated = 0;
    for (std::size_t i = 0; i < rows.size(); ++i) {
        const auto b = bands.at(i);
        const auto& row = rows[i];
        check(b.index == row.index && b.first_bin == row.first && b.last_bin == row.last,
              "geometric grid coverage");
        if (!row.index) {
            check(i == 0 && b.center_hz == 0 && b.lower_hz == 0 && b.upper_hz == 0,
                  "DC metadata");
        } else {
            const auto center = 1000 * std::pow(2.0L, static_cast<long double>(*row.index) / divisions);
            const auto half_step = std::pow(2.0L, 0.5L / divisions);
            near(b.center_hz, center, "base-two center");
            near(b.lower_hz, center / half_step, "nominal lower edge");
            near(b.upper_hz, center * half_step, "nominal upper edge");
        }
        Count sum = 0;
        for (const auto x : row.power) sum += x;
        const auto peak = std::max_element(row.power.begin(), row.power.end());
        near(b.mean_power, sum * factor / frames, "Welch-compatible mean");
        near(b.max_power, *peak * factor, "maximum simultaneous group power");
        check(b.max_frame == static_cast<Count>(peak - row.power.begin()), "earliest maximum");
        integrated += b.mean_power;
    }
    near(static_cast<double>(integrated), total * factor / frames, "selected power conservation");
}

void check_tables() {
    constexpr auto high = std::numeric_limits<unsigned>::max();
    const Layout layouts[] = {
        {16, 16000, 0, 8, 0}, {32, 48000, 0, 0, 16}, {32, 48000, 16, 16, 32},
        {128, 8000, 1, 64, 32}, {1024, 44100, 12, 311, 1024},
        {4096, 4096, 985, 1015, 256}, {65536, 1, 0, 32768, 16},
        {65536, high, 0, 32768, 65536}, {65536, 48000, 37, 32767, 2048},
        {65536, 192000, 32677, 32768, 64}
    };
    for (unsigned d : {1u, 3u, 6u, 12u, 24u}) {
        for (const auto p : layouts) check_layout(p, d);
    }
}

void check_peaks() {
    OctaveBands bands(4096, 4096, 990, 1010, 1024, 24);
    check(bands.size() == 1, "cropped 1 kHz band");
    Values data(2049);
    bands.update(data);
    check(bands.at(0).max_power == 0 && bands.at(0).max_frame == 0, "zero maximum");
    data[990] = 1;
    data[1000] = 0.5;
    bands.update(data);
    data[990] = 0;
    data[1010] = 1;
    bands.update(data);
    data[1010] = 0;
    bands.update(data);
    const auto b = bands.at(0);
    check(b.index == 0 && b.center_hz == 1000 && b.first_bin == 990 && b.last_bin == 1010,
          "center index zero differs from DC");
    check(b.max_frame == 1, "equal peak in a different bin");
    near(b.max_power, 1.25L / 12, "independent peak times must not be added");
    near(b.mean_power, 2.75L / 48, "silence included in denominator");

    OctaveBands quiet(16, 16000, 1, 1, 16, 1);
    Values spectrum(9);
    spectrum[1] = 1;
    quiet.update(spectrum);
    spectrum[1] = std::ldexp(1.0, -32);
    constexpr unsigned repeats = 1u << 18;
    for (unsigned i = 0; i < repeats; ++i) quiet.update(spectrum);
    near(quiet.at(0).mean_power, (1 + std::ldexp(1.0L, -46)) / (3 * (1 + repeats)),
         "compensated quiet frames");
}

template<class Error, class Function>
void rejects(Function fn) {
    try {
        fn();
    } catch (const Error&) {
        return;
    }
    throw std::runtime_error("invalid octave input accepted");
}

void check_validation() {
    for (unsigned d : {0u, 2u, 4u, 8u, 16u, 25u}) {
        rejects<std::invalid_argument>([&] { OctaveBands bad(16, 8000, 1, 8, 16, d); });
    }
    rejects<std::invalid_argument>([] { OctaveBands bad(17, 8000, 0, 8, 16, 3); });
    rejects<std::invalid_argument>([] { OctaveBands bad(16, 8000, 0, 8, 32, 3); });
    rejects<std::invalid_argument>([] { OctaveBands bad(16, 0, 1, 8, 16, 3); });
    rejects<std::invalid_argument>([] { OctaveBands bad(16, 8000, 2, 1, 16, 3); });
    rejects<std::invalid_argument>([] { OctaveBands bad(16, 8000, 0, 9, 16, 3); });
    OctaveBands b(16, 16000, 1, 7, 16, 3);
    rejects<std::logic_error>([&] { b.at(0); });
    rejects<std::out_of_range>([&] { b.at(b.size()); });
    rejects<std::invalid_argument>([&] { b.update(Values(8)); });
    rejects<std::invalid_argument>([&] { b.update(Values(10)); });
    Values input(9, 0.5);
    input[0] = std::numeric_limits<double>::quiet_NaN();  // Outside the selection.
    b.update(input);
    for (double x : {-0.1, std::numeric_limits<double>::infinity(),
                     std::numeric_limits<double>::quiet_NaN()}) {
        input[1] = 1;
        input[7] = x;
        rejects<std::invalid_argument>([&] { b.update(input); });
    }
    check(b.frames() == 1 && b.at(0).max_frame == 0, "rejected frame count");
    near(b.at(0).mean_power, 0.25L / 3, "rejected frame changed early bands");
}

}  // namespace

int main() {
    try {
        check_tables();
        check_peaks();
        check_validation();
        std::cout << "Octave band tests passed (50 reference tables)\n";
    } catch (const std::exception& error) {
        std::cerr << "Octave band test failed: " << error.what() << '\n';
        return 1;
    }
}
