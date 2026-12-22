#include "flux.hpp"

#include <cmath>
#include <iostream>
#include <limits>
#include <stdexcept>

namespace {

using sweepglass::FluxMeter;
using Bins = std::vector<double>;

void check(bool condition, const char* message) {
    if (!condition) throw std::runtime_error(message);
}

template<typename Function>
void rejects(Function fn) {
    try {
        fn();
    } catch (const std::invalid_argument&) {
        return;
    }
    throw std::runtime_error("accepted invalid spectral flux input");
}

void same(double actual, double expected) {
    check(std::abs(actual - expected) <= 2e-15 * std::abs(expected), "wrong RMS change");
}

void check_directions() {
    FluxMeter meter(16, 16, 0, 8);
    Bins data(9);
    check(!meter.update(data), "unexpected initial measurement");
    data[8] = data[0] = .8;
    data[5] = 1;
    auto step = meter.update(data).value();
    same(step.rise, std::sqrt((4 * .8 * .8 + 1) / 3));
    same(step.fall, 0);
    check(step.rise_bin == 0, "endpoint weight or earliest tie");
    data[0] = data[5] = 0;
    data[1] = data[2] = .5;
    step = meter.update(data).value();
    check(step.rise_bin == 1, "positive tie");
    same(step.rise, std::sqrt(.5 / 3));
    same(step.fall, std::sqrt((2 * .8 * .8 + 1) / 3));
    step = meter.update(data).value();
    same(step.rise, 0);
    same(step.fall, 0);
    data[8] = .9;
    step = meter.update(data).value();
    check(step.rise_bin == 8, "missed Nyquist");
}

void check_scaling() {
    for (unsigned n = 16; n <= 65536; n *= 2) {
        for (unsigned m = 16; m <= n; m *= 2) {
            Bins data(n / 2 + 1, 0.0);
            FluxMeter meter(n, m, 1, n / 2 - 1);
            meter.update(data);
            data.front() = data.back() = 1;
            data[1] = .25;
            const auto up = meter.update(data).value();
            same(up.rise, .25 * std::sqrt(static_cast<double>(m) / (3 * n)));
            check(up.rise_bin == 1, "leaked out-of-band change");
            data[1] = std::nextafter(.25, 0.0);
            const auto down = meter.update(data).value();
            same(down.fall, (.25 - data[1]) * std::sqrt(static_cast<double>(m) / (3 * n)));
            same(down.rise, 0);
        }
    }
}

void check_bad_data() {
    rejects([] { FluxMeter(16, 32, 0, 8); });
    rejects([] { FluxMeter(16, 16, 2, 1); });
    rejects([] { FluxMeter(16, 16, 3, 9); });
    FluxMeter meter(16, 16, 0, 8);
    rejects([&] { meter.update(Bins(8)); });
    Bins data(9);
    check(!meter.update(data), "bad update changed state");
    data[0] = .5;
    for (double bad : {-1.0, std::numeric_limits<double>::infinity(),
                       std::numeric_limits<double>::quiet_NaN()}) {
        data[8] = bad;
        rejects([&] { meter.update(data); });
    }
    data[8] = 0;
    same(meter.update(data)->rise, std::sqrt(.5 / 3));
}

}  // namespace

int main() {
    check_directions();
    check_scaling();
    check_bad_data();
    std::cout << "Spectral flux passed all 91 padding layouts and endpoint tests.\n";
}
