#include "zip_stream.hpp"

#include <algorithm>
#include <cstdint>
#include <iostream>
#include <random>
#include <stdexcept>
#include <string>
#include <vector>
#include <zlib.h>

namespace {
using sweepglass::ZipStream;
using Bytes = std::vector<unsigned char>;
struct Input { std::string name; Bytes data; };

void check(bool ok, const char* message) {
    if (!ok) throw std::runtime_error(message);
}

template<class Error, class Fn> void reject(Fn op) {
    try { op(); } catch (const Error&) { return; }
    throw std::runtime_error("expected ZIP error missing");
}

std::uint64_t read_le(const Bytes& bytes, std::size_t start, unsigned length) {
    std::uint64_t value = 0;
    while (length) value = value * 256 + bytes.at(start + --length);
    return value;
}

Bytes archive(const std::vector<Input>& inputs, std::size_t step) {
    Bytes result;
    ZipStream zip([&](const void* data, std::size_t count) {
        check(count > 0 && count <= 32768, "unexpected output block size");
        const auto* p = static_cast<const unsigned char*>(data);
        result.insert(result.end(), p, p + count);
    });
    for (const auto& input : inputs) {
        zip.begin(input.name);
        zip.write(nullptr, 0);
        for (std::size_t i = 0; i < input.data.size(); i += step) {
            zip.write(input.data.data() + i, std::min(step, input.data.size() - i));
        }
        zip.end();
    }
    zip.finish();
    return result;
}

// Parse from the end as a ZIP reader would. Cross-check every offset against
// the preceding local record, and inflate the raw payload independently.
void inspect(const Bytes& bytes, const std::vector<Input>& inputs) {
    check(bytes.size() >= 98, "missing end records");
    const auto get = [&](std::size_t at, unsigned width = 4) { return read_le(bytes, at, width); };
    const auto end = bytes.size() - 98;
    check(get(end) == 0x06064b50 && get(end + 4, 8) == 44 && get(end + 12, 2) == 45
          && get(end + 14, 2) == 45 && get(end + 16, 8) == 0, "ZIP64 end of directory");
    check(get(end + 24, 8) == inputs.size() && get(end + 32, 8) == inputs.size(), "member count");
    check(get(end + 56) == 0x07064b50 && get(end + 60) == 0 && get(end + 64, 8) == end
          && get(end + 72) == 1, "ZIP64 locator");
    check(get(end + 76) == 0x06054b50 && get(end + 80) == 0 && get(end + 84) == 0xffffffff
          && get(end + 88) == 0xffffffff && get(end + 92) == 0xffffffff && !get(end + 96, 2),
          "classic directory placeholders");
    const auto directory = static_cast<std::size_t>(get(end + 48, 8));
    check(directory <= end && end - directory == get(end + 40, 8), "directory span");
    std::size_t central = directory, local = 0;
    for (const auto& input : inputs) {
        const auto n = input.name.size();
        check(get(central) == 0x02014b50 && get(local) == 0x04034b50, "header signature");
        check(get(local + 4, 2) == 45 && get(local + 6, 2) == 8 && get(local + 8, 2) == 8
              && get(local + 10) == 0x00210000 && get(local + 14) == 0, "local ZIP flags and date");
        check(get(central + 4, 2) == 45 && get(central + 6, 2) == 45 && get(central + 8, 2) == 8
              && get(central + 10, 2) == 8 && get(central + 12) == 0x00210000, "central flags and date");
        check(get(local + 18) == 0xffffffff && get(local + 22) == 0xffffffff
              && get(central + 20) == 0xffffffff && get(central + 24) == 0xffffffff
              && get(central + 42) == 0xffffffff, "ZIP64 sentinels");
        check(get(local + 26, 2) == n && get(local + 28, 2) == 20 && get(central + 28, 2) == n
              && get(central + 30, 2) == 28, "name and extra lengths");
        for (std::size_t i = 0; i < n; ++i) {
            check(bytes.at(local + 30 + i) == input.name[i]
                  && bytes.at(central + 46 + i) == input.name[i], "member name");
        }
        const auto extra = central + 46 + n;
        check(get(extra) == 0x00180001 && get(extra + 4, 8) == input.data.size()
              && get(extra + 20, 8) == local, "central extra");
        check(get(local + 30 + n) == 0x00100001 && !get(local + 34 + n, 8)
              && !get(local + 42 + n, 8), "local extra");
        const auto start = local + 50 + n;
        const auto compressed = static_cast<std::size_t>(get(extra + 12, 8));
        check(start <= directory && compressed <= directory - start, "payload bounds");
        const auto descriptor = start + compressed;
        const auto checksum = crc32(0, input.data.data(), static_cast<uInt>(input.data.size()));
        check(get(descriptor) == 0x08074b50 && get(descriptor + 4) == checksum
              && get(central + 16) == checksum && get(descriptor + 8, 8) == compressed
              && get(descriptor + 16, 8) == input.data.size(), "descriptor or CRC");
        Bytes decoded(input.data.size() + 1);
        z_stream stream{};
        stream.next_in = const_cast<Bytef*>(bytes.data() + start);
        stream.avail_in = static_cast<uInt>(compressed);
        stream.next_out = decoded.data();
        stream.avail_out = static_cast<uInt>(decoded.size());
        check(inflateInit2(&stream, -MAX_WBITS) == Z_OK, "inflate setup");
        const int result = inflate(&stream, Z_FINISH);
        check(inflateEnd(&stream) == Z_OK && result == Z_STREAM_END && stream.avail_in == 0
              && stream.avail_out == 1, "raw DEFLATE boundary");
        decoded.pop_back();
        check(decoded == input.data, "member payload differs");
        local = descriptor + 24;
        central = extra + 28;
    }
    check(local == directory && central == end, "record boundary mismatch");
}

void payloads() {
    inspect(archive({}, 1), {});
    std::vector<Input> inputs{{"empty.npy", {}}, {"A-b_3.npy", Bytes(131089)},
                              {"zeros.npy", Bytes(65536)}, {"tail.npy", {9, 8, 7, 0, 6}}};
    std::mt19937 random(1701);
    for (auto& c : inputs[1].data) c = static_cast<unsigned char>(random());
    const auto reference = archive(inputs, 4093);
    inspect(reference, inputs);
    for (std::size_t step : {1u, 32768u, 200000u}) {
        check(reference == archive(inputs, step), "archive depends on write granularity");
    }
    std::vector<Input> many;
    for (unsigned i = 0; i < 32; ++i) {
        many.push_back({std::string(251, static_cast<char>('A' + i % 26)) + ".npy", {}});
        many.back().name[0] = i < 26 ? 'X' : 'Y';
    }
    inspect(archive(many, 1), many);
}

void errors() {
    reject<std::invalid_argument>([] { ZipStream zip(nullptr); });
    std::size_t written = 0;
    ZipStream zip([&](const void*, std::size_t count) { written += count; });
    for (const auto& name : std::vector<std::string>{"", ".npy", "a", "x.txt", "x.NPY", " x.npy",
            "../x.npy", "dir/x.npy", "dir\\x.npy", "D:x.npy", "x\ny.npy", "a.b.npy",
            std::string("a\0b.npy", 7), "\xff.npy", std::string(252, 'x') + ".npy"}) {
        reject<std::invalid_argument>([&] { zip.begin(name); });
    }
    reject<std::logic_error>([&] { zip.end(); });
    reject<std::logic_error>([&] { zip.write(nullptr, 0); });
    check(written == 0, "invalid operations changed archive");
    zip.begin("x.npy");
    reject<std::logic_error>([&] { zip.finish(); });
    reject<std::logic_error>([&] { zip.begin("y.npy"); });
    reject<std::invalid_argument>([&] { zip.write(nullptr, 1); });
    zip.end();
    reject<std::invalid_argument>([&] { zip.begin("x.npy"); });
    for (unsigned i = 1; i < 32; ++i) {
        zip.begin(std::to_string(i) + ".npy");
        zip.end();
    }
    reject<std::length_error>([&] { zip.begin("too_many.npy"); });
    zip.finish();
    reject<std::logic_error>([&] { zip.finish(); });
    reject<std::logic_error>([&] { zip.begin("z.npy"); });
    reject<std::logic_error>([&] { zip.end(); });
    reject<std::logic_error>([&] { zip.write("abc", 3); });
}

void failed_sink() {
    struct Error {};
    // One small member produces local, payload, descriptor, central and tail blocks.
    for (unsigned fail_at = 1; fail_at <= 5; ++fail_at) {
        unsigned calls = 0;
        ZipStream zip([&](const void*, std::size_t) { if (++calls == fail_at) throw Error{}; });
        reject<Error>([&] { zip.begin("x.npy"); zip.write("xyz", 3); zip.end(); zip.finish(); });
        reject<std::logic_error>([&] { zip.finish(); });
        reject<std::logic_error>([&] { zip.begin("y.npy"); });
        reject<std::logic_error>([&] { zip.write(nullptr, 0); });
        reject<std::logic_error>([&] { zip.end(); });
        check(calls == fail_at, "failed receiver called again");
    }
}
}  // namespace

int main() {
    payloads();
    errors();
    failed_sink();
    std::cout << "streaming ZIP64 tests passed\n";
}
