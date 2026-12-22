#include "triad_sequence.hpp"

#include <algorithm>
#include <cmath>
#include <iostream>
#include <limits>
#include <stdexcept>
#include <vector>

namespace {
using sweepglass::TriadResult;
using sweepglass::TriadSequence;
using sweepglass::TriadSpan;

void check(bool ok, const char* what) {
    if (!ok) throw std::runtime_error(what);
}

template<class Error, class Fn> void reject(Fn operation) {
    try { operation(); } catch (const Error&) { return; }
    throw std::runtime_error("invalid triad sequence operation accepted");
}

struct Expected {
    std::size_t at;  // Input size denotes EOF.
    TriadSpan span;
};

// Independent offline grouping. Discard the rejected observations, group
// indices by their distances and labels, then average each retained slice.
std::vector<Expected> reference(const std::vector<TriadResult>& x, unsigned gap, unsigned minimum) {
    std::vector<std::size_t> hits;
    for (std::size_t i = 0; i < x.size(); ++i) if (x[i].detected) hits.push_back(i);
    std::vector<Expected> result;
    for (std::size_t i = 0; i < hits.size();) {
        const auto& first = x[hits[i]];
        auto j = i + 1;
        while (j < hits.size() && hits[j] - hits[j - 1] <= gap + 1 &&
               x[hits[j]].root == first.root && x[hits[j]].minor == first.minor) ++j;
        if (j - i >= minimum) {
            long double coverage = 0, margin = 0, weakest = 0;
            for (auto k = i; k < j; ++k) {
                coverage += x[hits[k]].coverage;
                margin += x[hits[k]].margin;
                weakest += x[hits[k]].weakest;
            }
            const auto n = j - i;
            const auto at = std::min(hits[j - 1] + gap + 1, j == hits.size() ? x.size() : hits[j]);
            result.push_back({at, {first.root, first.minor, hits[i], hits[j - 1], n,
                                   static_cast<double>(coverage / n), static_cast<double>(margin / n),
                                   static_cast<double>(weakest / n)}});
        }
        i = j;
    }
    return result;
}

void compare(const std::vector<TriadResult>& x, unsigned gap, unsigned minimum) {
    const auto expected = reference(x, gap, minimum);
    TriadSequence stream(gap, minimum);
    std::size_t next = 0;
    for (std::size_t i = 0; i <= x.size(); ++i) {
        const auto actual = i == x.size() ? stream.finish() : stream.update(x[i]);
        check(actual.has_value() == (next < expected.size() && expected[next].at == i),
              "incorrect span timing");
        if (!actual) continue;
        const auto& span = expected[next++].span;
        check(actual->root == span.root && actual->minor == span.minor &&
              actual->first_frame == span.first_frame && actual->last_frame == span.last_frame &&
              actual->detected_frames == span.detected_frames, "incorrect span label or bounds");
        check(std::abs(actual->mean_coverage - span.mean_coverage) < 1e-15 &&
              std::abs(actual->mean_margin - span.mean_margin) < 1e-15 &&
              std::abs(actual->mean_weakest - span.mean_weakest) < 1e-15, "incorrect span means");
    }
    check(next == expected.size() && !stream.finish(), "missing or duplicated span at EOF");
}

constexpr TriadResult major{0, false, .75, .125, .15, true};
constexpr TriadResult minor{0, true, .82, .10, .125, true};
constexpr TriadResult other{11, true, .91, .15, .18, true};
constexpr TriadResult rejected{4, true, .95, .05, .20, false};

void exhaustive() {
    const TriadResult symbols[]{rejected, major, minor, other};
    for (unsigned length = 0; length <= 6; ++length) {
        std::vector<TriadResult> x(length);
        for (unsigned code = 0; code < (1u << (2 * length)); ++code) {
            for (unsigned i = 0; i < length; ++i) {
                x[i] = symbols[(code >> (2 * i)) & 3u];
                x[i].coverage += .005 * i;
                x[i].margin += .002 * i;
                x[i].weakest += .003 * i;
            }
            for (unsigned gap : {0u, 1u, 3u}) {
                for (unsigned minimum : {1u, 2u, 3u}) compare(x, gap, minimum);
            }
        }
    }
}

void limits() {
    std::vector<TriadResult> x(65538, rejected);
    x[0] = x[65536] = other;
    compare(x, 65535, 2);
    compare(x, 65534, 1);
    compare(x, 65535, std::numeric_limits<unsigned>::max());
    x[65536] = rejected;
    x[65537] = other;
    compare(x, 65535, 1);
    // A short conflicting run cannot be erased to join its neighbors.
    compare({major, major, minor, major, major}, 65535, 2);
    compare({other, rejected, minor, minor, rejected, other}, 1, 2);
    // Check accumulation on a long sequence against an analytic mean.
    TriadSequence stream(0, 65536);
    for (unsigned i = 0; i < 65536; ++i) {
        auto value = major;
        if (i % 2) value.coverage = .95;
        check(!stream.update(value), "premature long span");
    }
    const auto span = stream.finish();
    check(span && span->detected_frames == 65536 && span->last_frame == 65535 &&
          span->mean_coverage == .85 && span->mean_margin == major.margin &&
          span->mean_weakest == major.weakest, "long sequence mean or count");
}

void invalid() {
    reject<std::invalid_argument>([] { TriadSequence(0, 0); });
    reject<std::invalid_argument>([] { TriadSequence(65536, 1); });
    TriadSequence s(0, 2);
    check(!s.update(major), "single observation");
    reject<std::invalid_argument>([&] { s.update({12, true, 1, .1, .2, true}); });
    for (double bad : {-1., 1.01, std::numeric_limits<double>::quiet_NaN(),
                       std::numeric_limits<double>::infinity()}) {
        reject<std::invalid_argument>([&] { s.update({0, true, bad, .1, .2, true}); });
        reject<std::invalid_argument>([&] { s.update({0, true, 1, bad, .2, true}); });
        reject<std::invalid_argument>([&] { s.update({0, true, 1, .1, bad, true}); });
    }
    check(!s.update(major), "bad observation advanced frame counter");
    const auto span = s.finish();
    check(span && span->last_frame == 1 && !s.finish(), "idempotent finish");
    reject<std::logic_error>([&] { s.update(rejected); });
}
}  // namespace

int main() {
    exhaustive();
    limits();
    invalid();
    std::cout << "Triad sequence tests passed\n";
}
