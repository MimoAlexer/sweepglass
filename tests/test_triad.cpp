#include "triad.hpp"

#include <algorithm>
#include <cmath>
#include <iostream>
#include <limits>
#include <random>
#include <stdexcept>

namespace {
using Powers = std::array<long double, 12>;
using sweepglass::classify_triad;

void check(bool ok, const char* what) {
    if (!ok) throw std::runtime_error(what);
}

void reject(const Powers& x, double floor_db) {
    try { classify_triad(x, floor_db); } catch (const std::invalid_argument&) { return; }
    throw std::runtime_error("invalid triad arguments accepted");
}

void transpositions() {
    for (unsigned root = 0; root < 12; ++root) {
        for (bool minor : {false, true}) {
            Powers x{};
            x[root] = x[(root + (minor ? 3 : 4)) % 12] = x[(root + 7) % 12] = .125L;
            const auto r = classify_triad(x, -20);
            check(r.detected && r.root == root && r.minor == minor, "transposed triad");
            check(r.coverage == 1 && r.margin == 1.0 / 3 && r.weakest == 1.0 / 3, "equal triad");
        }
    }
    // Approximate 1 Hz FFT centers of C major and A minor at A4 = 440 Hz.
    for (double bass : {392., 220.}) {
        Powers x{};
        for (double f : {bass, 262., 330.}) {
            const auto midi = 69 + 12 * std::log2(f / 440);
            const auto lower = static_cast<unsigned>(midi);
            x[lower % 12] += .1L * (1 - (midi - lower));
            x[(lower + 1) % 12] += .1L * (midi - lower);
        }
        const auto r = classify_triad(x, -20);
        check(r.detected && r.root == (bass == 220 ? 9u : 0u) && r.minor == (bass == 220),
              "ordinary A4 tuning");
    }
}

void boundaries() {
    // C major wins 70:62 against C minor, with E contributing 10/100.
    // All three decision ratios and the level gate are inclusive.
    const Powers exact{30, 14, 0, 2, 10, 0, 14, 30};
    for (double floor : {0., -20., -60., -240.}) {
        auto x = exact;
        for (auto& value : x) value *= std::pow(10.0L, floor / 10.0L) / 100;
        const auto r = classify_triad(x, floor);
        check(r.detected && !r.minor && r.root == 0 && r.coverage == .70 &&
              r.margin == .08 && r.weakest == .10, "inclusive triad thresholds");
        if (floor < 0) {
            const auto quiet = classify_triad(x, std::nextafter(floor, 0.0));
            check(!quiet.detected && quiet.coverage == r.coverage && quiet.margin == r.margin &&
                  quiet.weakest == r.weakest, "quiet frame must keep its scores");
        }
    }
    auto x = exact;
    x[7] -= .001L;
    x[1] += .001L;
    const auto a = classify_triad(x, -30);
    check(!a.detected && a.coverage < .70 && a.margin == .08 && a.weakest == .10, "coverage gate");
    x = exact;
    x[3] += .001L;
    x[1] -= .001L;
    const auto b = classify_triad(x, -30);
    check(!b.detected && b.coverage == .70 && b.margin < .08 && b.weakest == .10, "margin gate");
    x = exact;
    x[4] -= .001L;
    x[3] -= .001L;
    x[0] += .002L;
    const auto c = classify_triad(x, -30);
    check(!c.detected && c.coverage > .70 && c.margin == .08 && c.weakest < .10, "weakest gate");
}

void ambiguous() {
    Powers x{};
    const auto silence = classify_triad(x, -240);
    check(!silence.detected && !silence.root && !silence.minor && !silence.coverage &&
          !silence.margin && !silence.weakest, "silence");
    for (unsigned i = 0; i < 12; ++i) {
        for (unsigned j = i; j < 12; ++j) {
            x = {};
            x[i] = x[j] = .25L;
            for (int level = 0; level < 2; ++level) {
                const auto r = classify_triad(x, -80);
                check(!r.detected && r.weakest == 0 && r.coverage >= .5, "single note or dyad");
                x[i] = x[j] = 1e-12L;
            }
        }
    }
    x = {};
    x[0] = x[3] = x[4] = x[7] = .125L;
    const auto tie = classify_triad(x, -80);
    check(!tie.detected && !tie.minor && tie.root == 0 && tie.coverage == .75 &&
          tie.margin == 0 && tie.weakest == .25, "major/minor ambiguity");
    x.fill(.05L);
    const auto flat = classify_triad(x, -80);
    check(!flat.detected && flat.root == 0 && !flat.minor && flat.margin == 0, "uniform chroma");
    x = {};
    x[0] = x[4] = x[7] = std::numeric_limits<long double>::max();
    const auto huge = classify_triad(x, 0);
    check(huge.detected && huge.coverage == 1 && huge.weakest == 1.0 / 3, "overflow-safe ratios");
    x[0] = x[4] = x[7] = std::numeric_limits<long double>::denorm_min();
    const auto tiny = classify_triad(x, -240);
    check(!tiny.detected && tiny.coverage == 1 && tiny.margin == 1.0 / 3, "subnormal powers");
}

// Independent integer oracle. Rotate pitch-class masks, rank every
// candidate by sorting and decide by cross-products without rounding.
void reference() {
    struct Choice { unsigned id, score, lowest; };
    std::mt19937 random(174);
    for (unsigned trial = 0; trial < 2048; ++trial) {
        std::array<unsigned, 12> p{};
        unsigned total = 0;
        for (unsigned i = 0; i < 3 + trial % 16; ++i) {
            const auto value = 1u + static_cast<unsigned>(random() % 50);
            p[random() % 12] += value;
            total += value;
        }
        std::array<Choice, 24> ranked{};
        for (unsigned id = 0; id < 24; ++id) {
            const unsigned base = id % 2 ? 0x089 : 0x091;
            const unsigned mask = (base << (id / 2)) | (base >> (12 - id / 2));
            auto& item = ranked[id];
            item = {id, 0, total};
            for (unsigned i = 0; i < 12; ++i) {
                if (!(mask & (1u << i))) continue;
                item.score += p[i];
                item.lowest = std::min(item.lowest, p[i]);
            }
        }
        std::sort(ranked.begin(), ranked.end(), [](const Choice& a, const Choice& b) {
            return a.score == b.score ? a.id < b.id : a.score > b.score;
        });
        const auto winner = ranked.front();
        const auto lead = winner.score - ranked[1].score;
        const bool accept = 10 * winner.score >= 7 * total && 25 * lead >= 2 * total &&
                            10 * winner.lowest >= total;
        Powers x{};
        std::copy(p.begin(), p.end(), x.begin());
        const auto r = classify_triad(x, -80);
        check(2 * r.root + r.minor == winner.id && r.detected == accept, "mask oracle decision");
        const auto near = [&](double value, unsigned n) { return std::abs(value * total - n) < 1e-12; };
        check(near(r.coverage, winner.score) && near(r.margin, lead) && near(r.weakest, winner.lowest),
              "mask oracle scores");
    }
}
}  // namespace

int main() {
    transpositions();
    boundaries();
    ambiguous();
    reference();
    reject({}, -241);
    reject({}, .1);
    for (double bad : {std::numeric_limits<double>::infinity(), std::numeric_limits<double>::quiet_NaN()}) {
        reject({}, bad);
        reject({1, 0, bad}, -60);
    }
    reject({0, -1}, -60);
    std::cout << "Triad classifier tests passed\n";
}
