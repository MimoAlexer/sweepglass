#include "json_text.hpp"

#include <cstddef>
#include <stdexcept>

namespace sweepglass {
namespace {

// Length of the first UTF-8 scalar in a nonempty span, or zero on error.
// Constraining the first continuation rules out overlong encodings,
// UTF-16 surrogates and values above U+10FFFF.
std::size_t scalar_size(std::string_view bytes) {
    const auto lead = static_cast<unsigned char>(bytes[0]);
    if (lead < 0x80) return 1;
    if (lead < 0xc2 || lead > 0xf4) return 0;
    const std::size_t width = lead < 0xe0 ? 2 : lead < 0xf0 ? 3 : 4;
    if (bytes.size() < width) return 0;
    const auto second = static_cast<unsigned char>(bytes[1]);
    if ((lead == 0xe0 && second < 0xa0) || (lead == 0xed && second >= 0xa0) ||
        (lead == 0xf0 && second < 0x90) || (lead == 0xf4 && second >= 0x90)) return 0;
    for (std::size_t i = 1; i < width; ++i) {
        if ((static_cast<unsigned char>(bytes[i]) & 0xc0) != 0x80) return 0;
    }
    return width;
}

void append_hex(std::string& out, unsigned char byte) {
    constexpr char digits[] = "0123456789abcdef";
    out += digits[byte >> 4];
    out += digits[byte & 15];
}

}  // namespace

bool valid_utf8(std::string_view bytes) {
    while (!bytes.empty()) {
        const auto width = scalar_size(bytes);
        if (!width) return false;
        bytes.remove_prefix(width);
    }
    return true;
}

std::string hex_bytes(std::string_view bytes) {
    std::string out;
    if (bytes.size() > out.max_size() / 2) throw std::length_error("hex string is too large");
    out.reserve(2 * bytes.size());
    for (char c : bytes) append_hex(out, static_cast<unsigned char>(c));
    return out;
}

std::string json_string(std::string_view bytes) {
    std::string out;
    out.reserve(bytes.size());
    out += '"';
    while (!bytes.empty()) {
        const auto width = scalar_size(bytes);
        if (!width) {
            out += "\xef\xbf\xbd";
            bytes.remove_prefix(1);  // A following byte may start a valid scalar.
            continue;
        }
        const auto scalar = bytes.substr(0, width);
        bytes.remove_prefix(width);
        if (width > 1) {
            if (scalar == "\xc2\x85") out += "\\u0085";
            else if (scalar == "\xe2\x80\xa8") out += "\\u2028";
            else if (scalar == "\xe2\x80\xa9") out += "\\u2029";
            else out.append(scalar);
            continue;
        }
        const auto byte = static_cast<unsigned char>(scalar.front());
        switch (byte) {
        case '"': out += "\\\""; break;
        case '\\': out += "\\\\"; break;
        case '\b': out += "\\b"; break;
        case '\f': out += "\\f"; break;
        case '\n': out += "\\n"; break;
        case '\r': out += "\\r"; break;
        case '\t': out += "\\t"; break;
        default:
            if (byte < 0x20 || byte == 0x7f) {
                out += "\\u00";
                append_hex(out, byte);
            } else {
                out += scalar.front();
            }
        }
    }
    out += '"';
    return out;
}

}  // namespace sweepglass
