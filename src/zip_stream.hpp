#pragma once

#include <cstddef>
#include <functional>
#include <memory>
#include <string>

namespace sweepglass {

// Forward-only ZIP64 for up to 32 unique, flat, ASCII .npy members.
// The receiver must consume each block synchronously or throw. A failed
// receiver invalidates the stream. Only finish() writes the directory.
class ZipStream {
public:
    explicit ZipStream(std::function<void(const void*, std::size_t)> append);
    ~ZipStream();
    ZipStream(const ZipStream&) = delete;
    ZipStream& operator=(const ZipStream&) = delete;

    void begin(const std::string& name);
    void write(const void* data, std::size_t size);
    void end();
    void finish();

private:
    struct Impl;
    std::unique_ptr<Impl> impl_;
};

}  // namespace sweepglass
