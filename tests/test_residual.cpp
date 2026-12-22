#include "pcm32.hpp"

#include <algorithm>
#include <cmath>
#include <iostream>
#include <limits>
#include <random>
#include <stdexcept>

namespace {
using sweepglass::encode_pcm32;
using sweepglass::residual_pcm32;
using Samples = std::vector<double>;
using Word = std::int64_t;
constexpr Word low = -2147483648LL, high = 2147483647LL;
constexpr double lsb = 0x1p-31;

void check(bool ok, const char* what) {
    if (!ok) throw std::runtime_error(what);
}

template<class Error, class Fn> void reject(Fn op) {
    try { op(); } catch (const Error&) { return; }
    throw std::runtime_error("invalid residual input accepted");
}

// Independent rounding by fractional signed code, without round() or
// adding 0.5 before truncation (which could change a near-tie).
Word quantize(double sample) {
    const double scaled = std::ldexp(sample, 31);
    Word whole = static_cast<Word>(scaled);
    const double fraction = scaled - static_cast<double>(whole);
    if (fraction >= .5) ++whole;
    if (fraction <= -.5) --whole;
    return whole > high ? high : whole;
}

std::vector<Word> stored(const Samples& samples) {
    std::vector<unsigned char> bytes(4 * samples.size());
    encode_pcm32(samples.data(), samples.size(), bytes.data());
    std::vector<Word> words;
    for (std::size_t i = 0; i < bytes.size(); i += 4) {
        Word raw = 0;
        for (unsigned j = 4; j > 0; --j) raw = raw * 256 + bytes[i + j - 1];
        words.push_back(raw > high ? raw - 4294967296LL : raw);
    }
    return words;
}

void compare(const Samples& original, const Samples& kept) {
    const auto n = original.size();
    Samples out(n + 2, 3.25), want(n);
    const auto clipped = residual_pcm32(original.data(), kept.data(), out.data() + 1, n);
    check(out[0] == 3.25 && out[n + 1] == 3.25, "residual buffer overrun");
    const auto source_words = stored(original);
    const auto kept_words = stored(kept);
    const auto difference_words = stored(Samples(out.begin() + 1, out.end() - 1));
    std::uint64_t expected_clips = 0;
    for (std::size_t i = 0; i < n; ++i) {
        const auto a = quantize(original[i]), b = quantize(kept[i]);
        check(source_words[i] == a && kept_words[i] == b, "encoder quantization changed");
        const Word difference = a - b;
        const Word code = difference > high ? high : difference < low ? low : difference;
        want[i] = static_cast<double>(code) * lsb;
        check(out[i + 1] == want[i] && difference_words[i] == code, "residual word mismatch");
        if (code != difference) ++expected_clips;
        else check(kept_words[i] + difference_words[i] == source_words[i], "failed recombination");
    }
    check(clipped == expected_clips, "incorrect residual clip count");
    auto a = original, b = kept;
    check(residual_pcm32(a.data(), kept.data(), a.data(), n) == clipped && a == want,
          "in-place original");
    check(residual_pcm32(original.data(), b.data(), b.data(), n) == clipped && b == want,
          "in-place kept");
}

void boundaries() {
    const Samples original{0, -lsb, -lsb, -2 * lsb, 1, -1, 1, -1, .5 * lsb, -.5 * lsb};
    const Samples kept{-1, -1, 1, 1, 0, 0, -1, 1, -.5 * lsb, .5 * lsb};
    const std::vector<Word> expected{high, high, low, low, high, low, high, low, 2, -2};
    Samples out(original.size());
    check(residual_pcm32(original.data(), kept.data(), out.data(), out.size()) == 4,
          "exact rails or +1 saturation counted as clipped differences");
    check(stored(out) == expected, "known rail and half-count words");
    const double below = std::nextafter(lsb / 2, 0.);
    const double above = std::nextafter(lsb / 2, 1.);
    const Samples cases{-1., -1. + .5 * lsb, -1. + 1.5 * lsb, -.75, -1.5 * lsb, -above,
                        -.5 * lsb, -below, -0., 0., below, .5 * lsb, above, 1.5 * lsb,
                        .75, 1. - 1.5 * lsb, 1. - lsb, 1. - .5 * lsb, std::nextafter(1., 0.), 1.};
    for (double x : cases) compare(cases, Samples(cases.size(), x));
}

void randomized() {
    std::mt19937 rng(8173);
    Samples original(65537), kept(original.size());
    for (std::size_t i = 0; i < original.size(); ++i) {
        original[i] = static_cast<double>(static_cast<Word>(rng()) + low) * lsb;
        kept[i] = static_cast<double>(static_cast<Word>(rng()) + low) * lsb;
    }
    compare(original, kept);
    // Include quarter counts and arbitrary off-grid values after gain.
    std::uniform_real_distribution<double> level(-1., 1.);
    for (std::size_t i = 0; i < original.size(); ++i) {
        original[i] += static_cast<double>(i % 4) * .25 * lsb;
        kept[i] = level(rng);
    }
    compare(original, kept);
    check(residual_pcm32(kept.data(), kept.data(), kept.data(), kept.size()) == 0 &&
          std::all_of(kept.begin(), kept.end(), [](double x) { return x == 0; }), "self residual");
}

void invalid() {
    check(residual_pcm32(nullptr, nullptr, nullptr, 0) == 0, "zero count");
    const Samples valid{1, .125, -.25};
    Samples out(valid.size(), 7);
    const auto* x = valid.data();
    reject<std::invalid_argument>([&] { residual_pcm32(nullptr, x, out.data(), 1); });
    reject<std::invalid_argument>([&] { residual_pcm32(x, nullptr, out.data(), 1); });
    reject<std::invalid_argument>([&] { residual_pcm32(x, x, nullptr, 1); });
    constexpr auto limit = std::numeric_limits<std::size_t>::max();
    for (auto n : {limit, limit / sizeof(double) + 1}) {
        reject<std::length_error>([&] { residual_pcm32(x, x, out.data(), n); });
    }
    for (double value : {std::nextafter(-1., -2.), std::nextafter(1., 2.),
                         std::numeric_limits<double>::quiet_NaN(),
                         std::numeric_limits<double>::infinity(),
                         -std::numeric_limits<double>::infinity()}) {
        const Samples bad{0., 0., value};
        reject<std::invalid_argument>([&] { residual_pcm32(x, bad.data(), out.data(), 3); });
        reject<std::invalid_argument>([&] { residual_pcm32(bad.data(), x, out.data(), 3); });
        check(out == Samples(3, 7), "invalid sample changed output");
    }
}
}  // namespace

int main() {
    boundaries();
    randomized();
    invalid();
    std::cout << "PCM32 residual tests passed\n";
}
