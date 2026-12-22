#include "output.hpp"
#include "interrupt.hpp"

#include <cerrno>
#include <fcntl.h>
#include <random>
#include <cstring>
#include <stdexcept>
#include <string>
#include <unistd.h>

namespace sweepglass {
namespace fs = std::filesystem;

namespace {

[[noreturn]] void failed(const fs::path& p) {
    const int error = errno ? errno : EIO;
    throw std::runtime_error("cannot write '" + p.string() + "': " + std::strerror(error));
}

bool same(const fs::path& a, const fs::path& b) {
    return fs::weakly_canonical(fs::absolute(a)) == fs::weakly_canonical(fs::absolute(b))
        || (fs::exists(a) && fs::exists(b) && fs::equivalent(a, b));
}

std::optional<struct stat> entry(const fs::path& p) {
    struct stat state{};
    if (::lstat(p.c_str(), &state) == 0) return state;  // Never follow a target symlink.
    if (errno == ENOENT) return std::nullopt;
    failed(p);
}

bool same_file(const struct stat& a, const struct stat& b) {
    return a.st_dev == b.st_dev && a.st_ino == b.st_ino;
}

bool unchanged(const struct stat& a, const struct stat& b) {
    if (!same_file(a, b) || a.st_mode != b.st_mode ||
        a.st_size != b.st_size || a.st_ctime != b.st_ctime || a.st_mtime != b.st_mtime) return false;
#ifdef __APPLE__
    return a.st_ctimespec.tv_nsec == b.st_ctimespec.tv_nsec &&
           a.st_mtimespec.tv_nsec == b.st_mtimespec.tv_nsec;
#else
    return a.st_ctim.tv_nsec == b.st_ctim.tv_nsec && a.st_mtim.tv_nsec == b.st_mtim.tv_nsec;
#endif
}

}  // namespace

OutputSet::OutputSet(const fs::path& source, const std::vector<fs::path>& targets, bool force,
                     const fs::path& reference, const fs::path& comparison) {
    if (!fs::is_regular_file(source)) {
        throw std::runtime_error("expected a regular WAV file: " + source.string());
    }
    if (!reference.empty() && !fs::is_regular_file(reference)) {
        throw std::runtime_error("--noise-file needs a regular WAV file: " + reference.string());
    }
    if (!comparison.empty() && !fs::is_regular_file(comparison)) {
        throw std::runtime_error("--reference needs a regular WAV file: " + comparison.string());
    }
    for (const auto& path : targets) {
        if (path.empty()) continue;
        const auto dir = fs::absolute(path).parent_path();
        if (!fs::is_directory(dir) || path.filename().empty()) {
            throw std::runtime_error("invalid output path: " + path.string());
        }
        if (same(source, path)) throw std::runtime_error("refusing to overwrite the input WAV");
        if (!reference.empty() && same(reference, path)) {
            throw std::runtime_error("refusing to overwrite the --noise-file reference WAV");
        }
        if (!comparison.empty() && same(comparison, path)) {
            throw std::runtime_error("refusing to overwrite the --reference WAV");
        }
        for (const auto& prior : files_) {
            if (same(path, prior.target_)) throw std::runtime_error("outputs must have distinct paths");
        }
        files_.emplace_back(path, force);
    }
}

Output* OutputSet::open(const fs::path& path) {
    if (path.empty()) return nullptr;
    for (auto& out : files_) {
        if (out.target_ == path) {
            out.stage();
            return &out;
        }
    }
    throw std::logic_error("output missing from preflight");
}

void OutputSet::commit() {
    for (auto& out : files_) out.close();
    for (const auto& out : files_) out.recheck();
    // The final publication sequence is deliberately not interrupted midway.
    check_interrupted();
    for (auto& out : files_) out.commit();
}

Output::Output(const fs::path& path, bool force)
    : target_(path), parent_(path.has_parent_path() ? path.parent_path() : fs::path(".")),
      name_(path.filename()) {
    if (::stat(parent_.c_str(), &parent_id_) != 0) failed(target_);
    original_ = entry(path);
    if (original_ && !S_ISREG(original_->st_mode)) {
        throw std::runtime_error("output must be a regular file, not a link or device: " + path.string());
    }
    if (original_ && !force) {
        throw std::runtime_error("output already exists: " + path.string() + " (use --force to replace)");
    }
}

void Output::stage() {
    if (stream_) throw std::logic_error("output already open");
    // Anchor every name operation to the original directory, including cleanup.
    // On Linux O_PATH does not impose an extra directory read permission.
#if defined(O_PATH)
    constexpr int access = O_PATH;
#elif defined(O_SEARCH)
    constexpr int access = O_SEARCH;
#else
    constexpr int access = O_RDONLY;
#endif
    directory_ = ::open(parent_.c_str(), access | O_DIRECTORY | O_CLOEXEC);
    if (directory_ == -1) failed(target_);
    struct stat current{};
    if (::fstat(directory_, &current) != 0) failed(target_);
    if (!same_file(current, parent_id_)) {
        throw std::runtime_error("output directory changed: " + parent_.string());
    }
    int fd = -1;
    std::random_device random;
    for (unsigned attempt = 0; attempt < 64; ++attempt) {
        std::string candidate = ".sweepglass-" + std::to_string(random()) + "-" + std::to_string(random());
        if (candidate == name_) continue;
        fd = ::openat(directory_, candidate.c_str(), O_WRONLY | O_CREAT | O_EXCL | O_CLOEXEC, 0600);
        if (fd >= 0) {
            temp_.swap(candidate);
            break;
        }
        if (errno != EEXIST) failed(target_);
    }
    if (fd < 0) throw std::runtime_error("cannot allocate temporary file for " + target_.string());
    if (::fstat(fd, &temp_id_) != 0) {
        const int saved = errno;
        ::close(fd);
        ::unlinkat(directory_, temp_.c_str(), 0);
        temp_.clear();
        errno = saved;
        failed(target_);
    }
    stream_ = ::fdopen(fd, "wb");
    if (!stream_) {
        const int saved = errno;
        ::close(fd);
        errno = saved;
        failed(target_);
    }
}

bool Output::owns_temp() const noexcept {
    struct stat state{};
    return !temp_.empty() &&
           ::fstatat(directory_, temp_.c_str(), &state, AT_SYMLINK_NOFOLLOW) == 0 &&
           same_file(temp_id_, state);
}

Output::~Output() {
    if (stream_) std::fclose(stream_);
    if (owns_temp()) ::unlinkat(directory_, temp_.c_str(), 0);
    if (directory_ >= 0) ::close(directory_);
}

void Output::write(const void* data, std::size_t size) {
    check_interrupted();
    if (!size) return;
    errno = 0;
    if (std::fwrite(data, 1, size, stream_) != size || std::ferror(stream_)) failed(target_);
}

void Output::patch(std::uint64_t offset, const void* data, std::size_t size) {
    check_interrupted();
    errno = 0;
    if (std::fflush(stream_) != 0 || std::ferror(stream_)) failed(target_);
    const auto end = ::ftello(stream_);
    if (end < 0) failed(target_);
    const auto length = static_cast<std::uint64_t>(end);
    if (offset > length || size > length - offset) throw std::logic_error("header patch outside output");
    if (::fseeko(stream_, static_cast<off_t>(offset), SEEK_SET) != 0) failed(target_);
    write(data, size);
    if (std::fflush(stream_) != 0 || std::ferror(stream_) || ::fseeko(stream_, end, SEEK_SET) != 0) {
        failed(target_);
    }
}

void Output::close() {
    if (!stream_) throw std::logic_error("planned output was never opened");
    errno = 0;
    const int result = std::fclose(stream_);
    stream_ = nullptr;
    if (result != 0) failed(target_);
}

void Output::recheck() const {
    struct stat directory{};
    if (::stat(parent_.c_str(), &directory) != 0 || !same_file(directory, parent_id_)) {
        throw std::runtime_error("output directory moved during analysis: " + parent_.string());
    }
    if (!owns_temp()) {
        throw std::runtime_error("staged file changed during analysis: " + target_.string());
    }
    const auto current = entry(target_);
    if (current.has_value() != original_.has_value() || (current && !unchanged(*current, *original_))) {
        throw std::runtime_error("output changed during analysis: " + target_.string());
    }
}

void Output::commit() {
    recheck();
    if (original_) {
        // Only a pre-existing regular destination may be replaced by --force.
        // POSIX does not offer an atomic compare-and-rename for existing files.
        if (::renameat(directory_, temp_.c_str(), directory_, name_.c_str()) != 0) failed(target_);
    } else {
        // Link without replacement even with --force when the name was free.
        if (::linkat(directory_, temp_.c_str(), directory_, name_.c_str(), 0) != 0) failed(target_);
        if (::unlinkat(directory_, temp_.c_str(), 0) != 0) failed(target_);
    }
    temp_.clear();
}

}  // namespace sweepglass
