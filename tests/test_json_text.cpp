#include "json_text.hpp"

#include <iostream>
#include <stdexcept>

namespace {
using sweepglass::hex_bytes;
using sweepglass::json_string;
using sweepglass::valid_utf8;

void check(bool ok, const char* what) {
    if (!ok) throw std::runtime_error(what);
}

void basic() {
    check(json_string({}) == "\"\"" && valid_utf8({}) && hex_bytes({}).empty(), "empty input");
    check(json_string("a \"file\" \\path/\n") == R"("a \"file\" \\path/\n")", "JSON punctuation");
    std::string controls;
    for (unsigned i = 0; i < 32; ++i) controls += static_cast<char>(i);
    controls += '\x7f';
    check(valid_utf8(controls), "control bytes are valid ASCII");
    check(json_string(controls) ==
          R"("\u0000\u0001\u0002\u0003\u0004\u0005\u0006\u0007\b\t\n\u000b\f\r\u000e\u000f)"
          R"(\u0010\u0011\u0012\u0013\u0014\u0015\u0016\u0017\u0018\u0019\u001a\u001b\u001c\u001d\u001e\u001f\u007f")",
          "C0 and DEL escaping");
    check(json_string(u8"a\u0085b\u2028c\u2029d") == R"("a\u0085b\u2028c\u2029d")", "line separators");
    const std::string name = u8"café e\u0301 音 \U0001D11E \U0001F3B5.wav";
    check(valid_utf8(name) && json_string(name) == '"' + name + '"', "UTF-8 bytes changed");
    const std::string bytes("\0\xff\x01\x7f\xc3\xa9", 6);
    check(hex_bytes(bytes) == "00ff017fc3a9", "byte identity including NUL");
    const std::string digits = "0123456789abcdef";
    std::string all, expected;
    for (char high : digits) {
        for (char low : digits) {
            all += static_cast<char>(all.size());
            expected += high;
            expected += low;
        }
    }
    check(hex_bytes(all) == expected, "all byte pairs in lowercase");
}

void malformed() {
    const std::string replacement = "\xef\xbf\xbd";
    const auto bad = [&](const std::string& bytes) {
        std::string expected = "\"";
        for (std::size_t i = 0; i < bytes.size(); ++i) expected += replacement;
        expected += '"';
        check(!valid_utf8(bytes) && json_string(bytes) == expected, "expected one replacement per byte");
    };
    for (unsigned i = 128; i <= 255; ++i) bad(std::string(1, static_cast<char>(i)));
    for (const auto* bytes : {"\xc0\x80", "\xc1\xbf", "\xe0\x80\x80", "\xed\xa0\x80",
                              "\xed\xbf\xbf", "\xf4\x90\x80\x80", "\xf7\xbf\xbf\xbf",
                              "\xf8\x88\x80\x80\x80", "\xfe\xff", "\xe1\x80", "\xf0\x90\xbf"}) {
        bad(bytes);
    }
    const std::string mixed = "x\xe2\x80\xc2\xa2\xff\"\\\n\xf0\x90\x80!";
    const auto encoded = json_string(mixed);
    check(!valid_utf8(mixed) && valid_utf8(encoded), "recovery after malformed UTF-8");
    check(encoded == u8"\"x\uFFFD\uFFFD¢\uFFFD\\\"\\\\\\n\uFFFD\uFFFD\uFFFD!\"",
          "valid characters following a bad prefix");
    check(json_string("\xff") == json_string(replacement) && hex_bytes("\xff") != hex_bytes(replacement),
          "hex retains distinct path identities");
}

// Decode numeric payloads independently. At each possible lead and first
// continuation, test both endpoints of the remaining continuation range.
void boundaries() {
    for (unsigned lead = 0xc0; lead <= 0xf7; ++lead) {
        const unsigned width = lead < 0xe0 ? 2 : lead < 0xf0 ? 3 : 4;
        const unsigned minimum = width == 2 ? 0x80 : width == 3 ? 0x800 : 0x10000;
        for (unsigned second = 0x80; second < 0xc0; ++second) {
            for (unsigned fill : {0x80u, 0xbfu}) {
                std::string bytes(1, static_cast<char>(lead));
                unsigned code = lead & (0x7fu >> width);
                for (unsigned i = 1; i < width; ++i) {
                    const unsigned byte = i == 1 ? second : fill;
                    bytes += static_cast<char>(byte);
                    code = code * 64 + (byte & 63);
                }
                const bool scalar = code >= minimum && code <= 0x10ffff &&
                                    (code < 0xd800 || code > 0xdfff);
                check(valid_utf8(bytes) == scalar, "scalar range boundary");
                const auto output = json_string(bytes);
                check(valid_utf8(output), "invalid output encoding");
                if (scalar && code != 0x85) check(output == '"' + bytes + '"', "scalar preservation");
                if (!scalar) check(output.size() == 2 + 3 * width, "invalid scalar replacement count");
                for (unsigned i = 1; i < width; ++i) {
                    check(!valid_utf8(std::string_view(bytes).substr(0, i)), "incomplete scalar");
                    auto interrupted = bytes;
                    interrupted[i] = '"';
                    check(!valid_utf8(interrupted) && json_string(interrupted).find("\\\"") != std::string::npos,
                          "invalid continuation swallowed quote");
                }
            }
        }
    }
}
}  // namespace

int main() {
    basic();
    malformed();
    boundaries();
    std::cout << "JSON text and UTF-8 tests passed\n";
}
