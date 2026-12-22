#include "spectrum.hpp"
#include "window.hpp"

#include <algorithm>
#include <cmath>
#include <limits>
#include <stdexcept>

namespace sweepglass {

double dbfs(double amplitude) {
    return amplitude > 0 ? 20 * std::log10(amplitude) : -std::numeric_limits<double>::infinity();
}

double floor_amplitude(double floor_db) {
    if (!(floor_db >= -240.0 && floor_db <= 0.0)) {
        throw std::invalid_argument("unsupported dBFS floor");
    }
    // pow(10, log10(x)) can be slightly larger than x. Align the boundary
    // to the same dBFS calculation used by CSV, once per run rather than per bin.
    constexpr auto infinity = std::numeric_limits<double>::infinity();
    double x = std::pow(10.0, floor_db / 20.0);
    while (dbfs(x) < floor_db) x = std::nextafter(x, infinity);
    while (dbfs(std::nextafter(x, 0.0)) >= floor_db) x = std::nextafter(x, 0.0);
    return x;
}

Spectrum::Spectrum(std::size_t size, std::size_t window) {
    window = hann_length(size, window);
    const std::size_t half = size / 2;
    reversed_.resize(half);
    roots_.resize(half);
    work_.resize(half);
    window_.resize(window);
    amplitudes_.resize(half + 1);

    const double n = static_cast<double>(size);
    const double step = -2.0 * std::acos(-1.0) / n;
    for (std::size_t i = 0; i < half; ++i) {
        // Bit reversal for the half-size FFT of packed even/odd samples.
        reversed_[i] = (reversed_[i / 2] >> 1) | ((i & 1) * (half / 2));
        const double phase = step * static_cast<double>(i);
        roots_[i] = {std::cos(phase), std::sin(phase)};
    }
    // Periodic Hann divided by its coherent gain M/2. Reuse transform
    // roots when M divides N. Otherwise sample the exact M-point cosine.
    const auto stride = size / window;
    const auto m = static_cast<double>(window);
    for (std::size_t i = 0; i < window / 2; ++i) {
        const double cosine = size % window == 0 ? roots_[i * stride].real()
            : std::cos(2.0 * std::acos(-1.0) * static_cast<double>(i) / m);
        window_[i] = (1.0 - cosine) / m;
        window_[i + window / 2] = (1.0 + cosine) / m;
    }
}

const std::vector<double>& Spectrum::analyze(const std::vector<double>& samples,
                                             std::vector<std::complex<double>>* values) {
    if (values) {
        values->resize(amplitudes_.size());
        transform(samples, [this, values](std::size_t k, auto value) {
            amplitudes_[k] = std::abs(value);
            (*values)[k] = value;
        });
    } else {
        transform(samples, [this](std::size_t k, auto value) { amplitudes_[k] = std::abs(value); });
    }
    return amplitudes_;
}

void Spectrum::coefficients(const std::vector<double>& samples, std::vector<std::complex<double>>& out) {
    out.resize(amplitudes_.size());
    transform(samples, [&out](std::size_t k, auto value) { out[k] = value; });
}

template<typename Store>
void Spectrum::transform(const std::vector<double>& samples, Store store) {
    const std::size_t half = work_.size();
    if (samples.size() != window_.size()) {
        throw std::invalid_argument("sample count does not match Hann window length");
    }

    // A constant times the periodic Hann has only DC and its first
    // neighbor. Use that exact result for silence, DC and clipped plateaus,
    // avoiding FFT roundoff at a 0 dBFS power threshold. Sample 0 has zero
    // Hann weight and cannot affect the spectrum.
    const double level = samples[1];
    if ((level == 0.0 || samples.size() == 2 * half) &&
        std::all_of(samples.begin() + 2, samples.end(), [level](double x) { return x == level; })) {
        store(0, level);
        store(1, -level);
        for (std::size_t k = 2; k <= half; ++k) store(k, 0.0);
        return;
    }

    const auto active = samples.size() / 2;
    for (std::size_t i = 0; i < active; ++i) {
        const std::size_t even = 2 * i;
        work_[reversed_[i]] = {samples[even] * window_[even],
                              samples[even + 1] * window_[even + 1]};
    }
    for (std::size_t i = active; i < half; ++i) work_[reversed_[i]] = {};
    for (std::size_t width = 2; width <= half; width *= 2) {
        const std::size_t stride = 2 * half / width;
        for (std::size_t base = 0; base < half; base += width) {
            for (std::size_t j = 0; j < width / 2; ++j) {
                const auto a = work_[base + j];
                const auto b = work_[base + j + width / 2] * roots_[j * stride];
                work_[base + j] = a + b;
                work_[base + j + width / 2] = a - b;
            }
        }
    }

    // If Z = FFT(even + i*odd), Z[k] +/- conjugate(Z[-k]) recover
    // twice the even and twice the imaginary odd transforms. Their
    // factor of two supplies the one-sided gain on interior bins.
    store(0, work_[0].real() + work_[0].imag());
    store(half, work_[0].real() - work_[0].imag());
    for (std::size_t k = 1; k < half; ++k) {
        const auto a = work_[k];
        const auto b = std::conj(work_[half - k]);
        const auto odd = (a - b) * roots_[k];
        store(k, a + b + std::complex<double>(odd.imag(), -odd.real()));
    }
}

std::vector<Peak> peaks(const std::vector<double>& amplitudes, std::size_t limit,
                        double minimum, std::size_t first_bin, std::size_t last_bin) {
    std::vector<Peak> result;
    if (limit == 0) {
        return result;
    }

    const auto stronger = [](const Peak& a, const Peak& b) {
        return a.amplitude != b.amplitude ? a.amplitude > b.amplitude : a.bin < b.bin;
    };
    const auto eligible = [minimum](double x) { return x > 0.0 && x >= minimum; };
    const std::size_t count = amplitudes.size();
    result.reserve(std::min(limit, count));
    for (std::size_t first = 0; first < count; ++first) {
        if (!eligible(amplitudes[first])) {
            continue;
        }
        std::size_t last = first;
        while (last + 1 < count) {
            const double x = amplitudes[last];
            const double y = amplitudes[last + 1];
            // A Hann-windowed DC or Nyquist tone has a mathematically equal
            // neighbor after one-sided scaling. Allow a little roundoff here.
            const bool edge = last == 0 || last + 2 == count;
            constexpr double tolerance = 64.0 * std::numeric_limits<double>::epsilon();
            if (x != y && !(edge && eligible(y) &&
                            std::abs(x - y) <= tolerance * std::max(x, y))) {
                break;
            }
            ++last;
        }

        if ((first == 0 || amplitudes[first - 1] < amplitudes[first]) &&
            (last + 1 == count || amplitudes[last + 1] < amplitudes[last])) {
            const std::size_t bin = (first > 0 && last + 1 == count) ? last : first;
            // A cropped edge should not create a peak on a slope. Restrict
            // candidates only after comparing against both full-spectrum neighbors.
            if (bin < first_bin || bin > last_bin) {
                first = last;
                continue;
            }
            const Peak candidate{bin, amplitudes[bin]};
            // Keep the weakest retained peak at the top of a bounded heap.
            if (result.size() < limit) {
                result.push_back(candidate);
                std::push_heap(result.begin(), result.end(), stronger);
            } else if (stronger(candidate, result.front())) {
                std::pop_heap(result.begin(), result.end(), stronger);
                result.back() = candidate;
                std::push_heap(result.begin(), result.end(), stronger);
            }
        }
        first = last;
    }
    std::sort_heap(result.begin(), result.end(), stronger);
    return result;
}

}  // namespace sweepglass
