#include "program_power.hpp"

#include <stdexcept>

namespace sweepglass {

ProgramPower::ProgramPower(unsigned rate, const std::vector<double>& weights) {
    std::size_t active = 0;
    for (double weight : weights) {
        if (!(weight >= 0 && weight <= 2)) throw std::invalid_argument("invalid program weight");
        if (weight > 0) ++active;
    }
    if (!active) throw std::invalid_argument("program power requires a positive channel weight");

    // Compute the coefficients once, then copy the initial state by value.
    const KWeighting initial(rate);
    channels_.reserve(active);
    for (std::size_t i = 0; i < weights.size(); ++i) {
        if (weights[i] > 0) channels_.push_back({i, weights[i], initial});
    }
}

long double ProgramPower::energy(const double* frame) {
    if (!frame) throw std::invalid_argument("missing program sample frame");
    long double sum = 0;
    for (auto& channel : channels_) {
        const long double filtered = channel.filter.filter(frame[channel.index]);
        sum += channel.weight * (filtered * filtered);
    }
    return sum;
}

}  // namespace sweepglass
