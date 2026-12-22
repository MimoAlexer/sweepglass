#pragma once

#include <cmath>
#include <stdexcept>
#include <string>

namespace sweepglass {

class LevelScale {
public:
    explicit LevelScale(double floor_db, double ceiling_db = 0);

    // Clip before dividing. Even at subnormal spans no reciprocal or
    // out-of-range ratio is formed. Keep the original zero-ceiling mapping.
    double normalized(double db) const {
        if (std::isnan(db)) throw std::invalid_argument("NaN display level");
        if (db <= floor_) return 0;
        if (db >= ceiling_) return 1;
        if (ceiling_ == 0) return 1 - db / floor_;
        return (db - floor_) / (ceiling_ - floor_);
    }

    // Ticks 0..6 descend from ceiling to floor in absolute dBFS. Rounded
    // doubles can coincide on tiny spans. Only the labels may use offsets.
    double tick(unsigned i) const;
    std::string label(unsigned i) const;
    bool relative() const;

private:
    double floor_, ceiling_;
};

}  // namespace sweepglass
