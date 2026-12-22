#pragma once

#include <ostream>
#include <string>

namespace sweepglass::drawing {

inline constexpr char ink[] = "#12273b";
inline constexpr char muted[] = "#42566a";
inline constexpr char accent[] = "#07685e";

// All label contents come from program constants or numeric fields. Never
// include an input or output path in exported SVG markup.
inline void label(std::ostream& out, double x, double y, const std::string& contents,
                  const char* anchor, int size, const char* fill, bool bold = false) {
    out << "<text x=\"" << x << "\" y=\"" << y << "\" text-anchor=\"" << anchor
        << "\" font-size=\"" << size << "\" fill=\"" << fill << "\"";
    if (bold) out << " font-weight=\"bold\"";
    out << '>' << contents << "</text>\n";
}

inline void line(std::ostream& out, double a, double b, double c, double d,
                 const char* color, double opacity = 1.0) {
    out << "<path d=\"M" << a << ' ' << b << " L" << c << ' ' << d
        << "\" fill=\"none\" stroke=\"" << color << "\" stroke-opacity=\"" << opacity << "\"/>\n";
}

}  // namespace sweepglass::drawing
