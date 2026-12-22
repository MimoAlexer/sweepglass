#pragma once

#include <cstdio>
#include <cstdint>
#include <deque>
#include <filesystem>
#include <optional>
#include <string>
#include <string_view>
#include <sys/stat.h>
#include <vector>

namespace sweepglass {

// Each stream knows its destination so even mid-write errors identify the file.
class Output {
public:
    explicit Output(const std::filesystem::path& path, bool force);
    ~Output();
    Output(const Output&) = delete;
    Output& operator=(const Output&) = delete;
    void write(const void* data, std::size_t size);
    void write(std::string_view text) { write(text.data(), text.size()); }
    // Fill a reserved header field in this staging file and resume at the end.
    void patch(std::uint64_t offset, const void* data, std::size_t size);
private:
    friend class OutputSet;
    friend class BatchReservations;
    void stage();
    void close();
    void recheck() const;
    void commit();
    bool owns_temp() const noexcept;
    std::filesystem::path target_, parent_, name_;
    int directory_ = -1;
    struct stat parent_id_{}, temp_id_{};
    std::optional<struct stat> original_;
    std::string temp_;
    std::FILE* stream_ = nullptr;
};

// Validate all destinations as a group. Publish only after all streams close
// and every destination still matches the state recorded at preflight.
class OutputSet {
public:
    OutputSet(const std::filesystem::path& source,
              const std::vector<std::filesystem::path>& targets, bool force,
              const std::filesystem::path& reference = {}, const std::filesystem::path& comparison = {});
    Output* open(const std::filesystem::path& path);
    void commit();
private:
    friend class BatchReservations;
    std::deque<Output> files_;
};

}  // namespace sweepglass
