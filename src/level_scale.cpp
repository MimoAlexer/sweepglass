#include "level_scale.hpp"

#include <iomanip>
#include <locale>
#include <sstream>

namespace sweepglass {
namespace {

void check_index(unsigned i) {
    if (i > 6) throw std::out_of_range("display tick must be in 0..6");
}

long double interpolate(long double bottom, long double top, unsigned i) {
    // Both endpoints have the same sign. Weight before dividing to retain
    // subnormal spans and avoid cancellation near a zero ceiling.
    return (bottom * i + top * (6 - i)) / 6;
}

std::string format_tick(long double bottom, long double top, unsigned i) {
    if (!i && top == 0) return "0";
    std::ostringstream out;
    out.imbue(std::locale::classic());
    if (-bottom < 1e-280L) {
        // Even a single binary64 subnormal has six mathematical subdivisions.
        // Scale before interpolation so they survive when long double has
        // only binary64 range, then restore the exponent textually.
        out << std::scientific << std::setprecision(1)
            << interpolate(bottom * 1e300L, top * 1e300L, i);
        const std::string text = out.str();
        const auto e = text.find('e');
        return text.substr(0, e + 1) + std::to_string(std::stoi(text.substr(e + 1)) - 300);
    }
    const long double value = interpolate(bottom, top, i);
    // Default notation trims trailing decimals. Spend the remaining width
    // on precision, including the sign and any scientific exponent.
    for (int digits = 7; ; --digits) {
        out.str("");
        out << std::setprecision(digits) << value;
        const std::string text = out.str();
        if (text.size() <= 9 || digits == 2) return text;
    }
}

}  // namespace

LevelScale::LevelScale(double floor_db, double ceiling_db)
    : floor_(floor_db), ceiling_(ceiling_db) {
    if (!(floor_ >= -240 && floor_ < ceiling_ && ceiling_ <= 0)) {
        throw std::invalid_argument("display range requires -240 <= floor < ceiling <= 0");
    }
}

double LevelScale::tick(unsigned i) const {
    check_index(i);
    if (!i) return ceiling_;
    if (i == 6) return floor_;
    return static_cast<double>(interpolate(floor_, ceiling_, i));
}

bool LevelScale::relative() const {
    // Keep formatting out of construction and the per-pixel path.
    if (ceiling_ == 0) return false;
    std::string previous = format_tick(floor_, ceiling_, 0);
    for (unsigned i = 1; i <= 6; ++i) {
        const auto current = format_tick(floor_, ceiling_, i);
        if (previous == current) return true;
        previous = current;
    }
    return false;
}

std::string LevelScale::label(unsigned i) const {
    check_index(i);
    if (relative()) return format_tick(static_cast<long double>(floor_) - ceiling_, 0, i);
    return format_tick(floor_, ceiling_, i);
}

}  // namespace sweepglass
