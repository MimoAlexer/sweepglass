#include "gain_plan.hpp"

#include <algorithm>
#include <cmath>
#include <iostream>
#include <limits>
#include <random>
#include <stdexcept>

namespace {
using namespace sweepglass;

void check(bool ok, const char* what) {
    if (!ok) throw std::runtime_error(what);
}

void near(std::optional<double> value, long double expected, const char* what) {
    check(value && std::abs(*value - expected) < 3e-12L, what);
}

GainPlan verify(double level, double peak, double target, double ceiling) {
    const auto p = plan_gain(level, peak, target, ceiling);
    check(p.target_lufs == target && p.ceiling_dbtp == ceiling, "requested settings");
    const auto input_db = 20 * std::log10(static_cast<long double>(peak));
    near(p.input_peak_dbtp, input_db, "input peak");
    near(p.requested_gain_db, target - level, "requested gain");
    near(p.peak_limit_db, ceiling - input_db, "peak limit");
    check(p.peak_limited == (*p.peak_limit_db < *p.requested_gain_db), "strict peak limitation");
    near(p.gain_db, std::min<long double>(target - level, ceiling - input_db), "selected gain");
    near(p.estimated_lufs, level + *p.gain_db, "estimated loudness");
    near(p.estimated_peak_dbtp, input_db + *p.gain_db, "estimated peak");
    check(*p.estimated_lufs <= target && *p.estimated_peak_dbtp <= ceiling, "nominal ceilings");
    const auto gain = p.gain_linear.value();
    check(gain > 0 && std::isfinite(gain) && gain * peak <= std::pow(10., ceiling / 20),
          "rounded amplitude above ceiling");
    // Independent linear-domain reference. Avoid overflow for tiny peaks
    // by checking whether the requested multiplier already fits.
    const auto wanted = std::pow(10.L, (target - level) / 20.L);
    const auto maximum = std::pow(10.L, ceiling / 20.L);
    const auto expected = peak <= maximum / wanted ? wanted : maximum / peak;
    check(std::abs(gain / expected - 1) < 5e-14L, "incorrect amplitude scaling");
    return p;
}

void ordinary() {
    const auto quieter = verify(-18, .25, -23, -1);
    check(!quieter.peak_limited && quieter.gain_db == -5 && quieter.estimated_lufs == -23,
          "requested attenuation");
    const auto louder = verify(-40, .01, -20, -3);
    check(!louder.peak_limited && louder.gain_linear == 10, "unlimited gain");
    const auto cap = verify(-40, .25, -14, -6);
    check(cap.peak_limited && *cap.gain_db > 0 && cap.estimated_peak_dbtp == -6,
          "limited amplification");
    const auto hot = verify(-15, 2, -20, 0);
    check(hot.peak_limited && hot.gain_linear == .5 && *hot.estimated_lufs < -20,
          "above-unity true peak requires extra attenuation");
    const auto unchanged = verify(-16, .5, -16, -1);
    check(unchanged.gain_db == 0 && unchanged.gain_linear == 1 && !unchanged.peak_limited,
          "no adjustment");
    const auto blocked = verify(-22, 1, -16, 0);
    check(blocked.gain_linear == 1 && blocked.peak_limited, "no gain available");
}

void boundaries() {
    const auto equal = verify(-20, 1, -20, 0);
    check(!equal.peak_limited && equal.gain_linear == 1, "exact tie");
    check(verify(std::nextafter(-20., -21.), 1, -20, 0).peak_limited, "one ULP over");
    check(!verify(std::nextafter(-20., -19.), 1, -20, 0).peak_limited, "one ULP under");

    // On common libm builds, the direct ratio product can round upward in
    // the first case. In the second, the nominal dB gain ties the limit.
    const auto capped = verify(-35, .1, 0, -1);
    check(capped.peak_limited, "rounded ratio cap");
    const auto tie = verify(-18, .1, 0, -2);
    check(tie.requested_gain_db == tie.peak_limit_db && !tie.peak_limited, "rounded tie");
    verify(-70, std::numeric_limits<double>::denorm_min(), 0, -30);
    verify(40, std::numeric_limits<double>::max(), -70, -30);
    verify(40, .125, -70, 0);
    verify(-70, .01, -70, -30);
}

void missing() {
    for (double peak : {0., -0., .25, 1.25}) {
        const auto p = plan_gain(std::nullopt, peak, -14, -1);
        check(p.target_lufs == -14 && p.ceiling_dbtp == -1 && !p.requested_gain_db
              && !p.peak_limit_db && !p.gain_db && !p.gain_linear && !p.estimated_lufs
              && !p.estimated_peak_dbtp && !p.peak_limited, "gain without loudness");
        if (peak) near(p.input_peak_dbtp, 20 * std::log10(peak), "standalone input peak");
        else check(!p.input_peak_dbtp, "zero peak cannot be expressed in dBTP");
    }
}

void reject(std::optional<double> level, double peak, double target, double ceiling) {
    try { plan_gain(level, peak, target, ceiling); } catch (const std::invalid_argument&) { return; }
    throw std::runtime_error("invalid gain plan accepted");
}

void invalid() {
    const auto inf = std::numeric_limits<double>::infinity();
    for (const auto bad : {inf, -inf, std::numeric_limits<double>::quiet_NaN()}) {
        reject(bad, .5, -20, -1);
        reject(std::nullopt, bad, -20, -1);
        reject(-20, .5, bad, -1);
        reject(std::nullopt, .5, -20, bad);
    }
    reject(-70, 0, -20, 0);
    reject(std::nullopt, -.1, -20, -1);
    reject(std::nextafter(-70., -71.), .5, -20, -1);
    reject(std::nextafter(40., 41.), .5, -20, -1);
    reject(-20, .5, std::nextafter(-70., -71.), -1);
    reject(-20, .5, .01, -1);
    reject(-20, .5, -20, std::nextafter(-30., -31.));
    reject(-20, .5, -20, .01);
}
}  // namespace

int main() {
    ordinary();
    boundaries();
    missing();
    invalid();
    std::mt19937 rng(1579);
    for (int i = 0; i < 4096; ++i) {
        const auto level = static_cast<double>(rng() % 11001) / 100 - 70;
        const auto target = -static_cast<double>(rng() % 7001) / 100;
        const auto ceiling = -static_cast<double>(rng() % 3001) / 100;
        const auto peak = static_cast<double>(1 + rng() % 200000) / 100000;
        verify(level, peak, target, ceiling);
    }
    std::cout << "gain plan tests passed\n";
}
