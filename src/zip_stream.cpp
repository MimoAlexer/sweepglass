#include "zip_stream.hpp"

#include <algorithm>
#include <array>
#include <cstdint>
#include <limits>
#include <stdexcept>
#include <utility>
#include <zlib.h>

namespace sweepglass {
namespace {

constexpr std::size_t max_name = 255;
constexpr unsigned version = 45;  // ZIP64, DOS host
constexpr unsigned sentinel = 0xffffffffu;

bool safe_name(const std::string& name) {
    if (name.size() <= 4 || name.size() > max_name || name.compare(name.size() - 4, 4, ".npy")) {
        return false;
    }
    for (std::size_t i = 0; i < name.size() - 4; ++i) {
        const char c = name[i];
        if (!(('A' <= c && c <= 'Z') || ('a' <= c && c <= 'z') || ('0' <= c && c <= '9')
              || c == '-' || c == '_')) return false;
    }
    return true;
}

struct Member {
    std::string name;
    std::uint64_t offset = 0, raw = 0, compressed = 0;
    std::uint32_t crc = 0;
};

// The longest record is a central header, name and ZIP64 extra field.
struct Record {
    unsigned char bytes[46 + max_name + 28];
    std::size_t size = 0;

    void put(std::uint64_t value, unsigned width) {
        for (unsigned i = 0; i < width; ++i) {
            bytes[size++] = static_cast<unsigned char>(value);
            value >>= 8;
        }
    }

    void header(const Member& item, bool central) {
        put(central ? 0x02014b50 : 0x04034b50, 4);
        if (central) put(version, 2);
        put(version, 2);
        put(8, 2);  // CRC and sizes follow the compressed data.
        put(Z_DEFLATED, 2);
        put(0, 2);
        put(33, 2);  // 1980-01-01, midnight
        put(central ? item.crc : 0, 4);
        put(sentinel, 4);
        put(sentinel, 4);
        put(item.name.size(), 2);
        put(central ? 28 : 20, 2);
        if (central) {
            put(0, 2);  // No comment.
            put(0, 2);  // Single disk.
            put(0, 2);
            put(0, 4);
            put(sentinel, 4);
        }
        for (char c : item.name) bytes[size++] = static_cast<unsigned char>(c);
        put(1, 2);  // ZIP64 extended information
        put(central ? 24 : 16, 2);
        put(item.raw, 8);
        put(item.compressed, 8);
        if (central) put(item.offset, 8);
    }
};

}  // namespace

struct ZipStream::Impl {
    enum class State { ready, open, done, failed };
    State state = State::ready;
    std::function<void(const void*, std::size_t)> append;
    std::array<Member, 32> members;
    std::size_t count = 0;
    std::uint64_t offset = 0, payload = 0;
    z_stream stream{};
    std::array<Bytef, 32768> buffer;

    explicit Impl(std::function<void(const void*, std::size_t)> callback)
        : append(std::move(callback)) {
        if (!append) throw std::invalid_argument("missing ZIP receiver");
        if (deflateInit2(&stream, Z_BEST_SPEED, Z_DEFLATED, -MAX_WBITS, 8, Z_DEFAULT_STRATEGY) != Z_OK) {
            throw std::runtime_error("ZIP compressor initialization failed");
        }
    }

    ~Impl() { deflateEnd(&stream); }

    void require(State expected) const {
        if (state != expected) throw std::logic_error("invalid ZIP stream state");
    }

    void emit(const void* data, std::size_t size) {
        const auto previous = state;
        state = State::failed;  // An append exception must not allow a retry.
        if (size > std::numeric_limits<std::uint64_t>::max() - offset) {
            throw std::length_error("ZIP archive too large");
        }
        append(data, size);
        offset += size;
        state = previous;
    }

    void emit(const Record& record) { emit(record.bytes, record.size); }

    void reset_buffer() {
        stream.next_out = buffer.data();
        stream.avail_out = static_cast<uInt>(buffer.size());
    }

    void compress(int flush) {
        for (;;) {
            const int result = deflate(&stream, flush);
            if (result != Z_OK && result != Z_STREAM_END) {
                state = State::failed;
                throw std::runtime_error("ZIP compression failed");
            }
            if (!stream.avail_out || result == Z_STREAM_END) {
                const auto size = buffer.size() - stream.avail_out;
                if (size) emit(buffer.data(), size);
                reset_buffer();
            }
            if (result == Z_STREAM_END || (flush == Z_NO_FLUSH && !stream.avail_in)) break;
        }
    }
};

ZipStream::ZipStream(std::function<void(const void*, std::size_t)> append)
    : impl_(std::make_unique<Impl>(std::move(append))) {}
ZipStream::~ZipStream() = default;

void ZipStream::begin(const std::string& name) {
    auto& z = *impl_;
    z.require(Impl::State::ready);
    if (!safe_name(name)) throw std::invalid_argument("invalid ZIP member name");
    if (z.count == z.members.size()) throw std::length_error("too many ZIP members");
    for (std::size_t i = 0; i < z.count; ++i) {
        if (z.members[i].name == name) throw std::invalid_argument("duplicate ZIP member name");
    }
    auto& member = z.members[z.count];
    member.name = name;
    member.offset = z.offset;
    if (deflateReset(&z.stream) != Z_OK) {
        z.state = Impl::State::failed;
        throw std::runtime_error("ZIP compressor reset failed");
    }
    z.reset_buffer();
    Record header;
    header.header(member, false);
    z.emit(header);
    z.payload = z.offset;
    ++z.count;
    z.state = Impl::State::open;
}

void ZipStream::write(const void* data, std::size_t size) {
    auto& z = *impl_;
    z.require(Impl::State::open);
    if (size && !data) throw std::invalid_argument("missing ZIP input");
    auto& member = z.members[z.count - 1];
    if (size > std::numeric_limits<std::uint64_t>::max() - member.raw) {
        throw std::length_error("ZIP member too large");
    }
    auto* input = static_cast<const Bytef*>(data);
    while (size) {
        const auto n = static_cast<uInt>(std::min<std::size_t>(size, std::numeric_limits<uInt>::max()));
        member.crc = static_cast<std::uint32_t>(crc32(member.crc, input, n));
        z.stream.next_in = const_cast<Bytef*>(input);  // Legacy zlib takes a mutable pointer.
        z.stream.avail_in = n;
        z.compress(Z_NO_FLUSH);
        member.raw += n;
        input += n;
        size -= n;
    }
    z.stream.next_in = Z_NULL;  // The caller can release this row immediately.
}

void ZipStream::end() {
    auto& z = *impl_;
    z.require(Impl::State::open);
    z.compress(Z_FINISH);
    auto& member = z.members[z.count - 1];
    member.compressed = z.offset - z.payload;
    Record descriptor;
    descriptor.put(0x08074b50, 4);
    descriptor.put(member.crc, 4);
    descriptor.put(member.compressed, 8);
    descriptor.put(member.raw, 8);
    z.emit(descriptor);
    z.state = Impl::State::ready;
}

void ZipStream::finish() {
    auto& z = *impl_;
    z.require(Impl::State::ready);
    const auto directory = z.offset;
    for (std::size_t i = 0; i < z.count; ++i) {
        Record header;
        header.header(z.members[i], true);
        z.emit(header);
    }
    const auto end = z.offset;
    Record tail;
    tail.put(0x06064b50, 4);  // ZIP64 end of central directory
    tail.put(44, 8);
    tail.put(version, 2);
    tail.put(version, 2);
    tail.put(0, 8);  // Disk numbers.
    tail.put(z.count, 8);
    tail.put(z.count, 8);
    tail.put(end - directory, 8);
    tail.put(directory, 8);
    tail.put(0x07064b50, 4);  // ZIP64 locator
    tail.put(0, 4);
    tail.put(end, 8);
    tail.put(1, 4);
    tail.put(0x06054b50, 4);  // Classic end record points readers to ZIP64.
    tail.put(0, 4);
    tail.put(sentinel, 4);
    tail.put(sentinel, 4);
    tail.put(sentinel, 4);
    tail.put(0, 2);
    z.emit(tail);
    z.state = Impl::State::done;
}

}  // namespace sweepglass
