#include "batch_paths.hpp"

#include <algorithm>
#include <stdexcept>
#include <string>
#include <string_view>

namespace sweepglass {
namespace fs = std::filesystem;
namespace {

bool wave_extension(const fs::path& file) {
    auto extension = file.extension().string();
    for (auto& c : extension) {
        if (c >= 'A' && c <= 'Z') c = static_cast<char>(c - 'A' + 'a');
    }
    return extension == ".wav" || extension == ".wave" || extension == ".rf64";
}

}  // namespace

std::vector<fs::path> batch_inputs(const fs::path& directory) {
    if (!fs::is_directory(directory)) {
        throw std::runtime_error("batch input is not a directory: " + directory.string());
    }
    std::vector<fs::path> files;
    for (const auto& entry : fs::directory_iterator(directory)) {
        if (wave_extension(entry.path()) && fs::is_regular_file(entry.symlink_status())) {
            files.push_back(entry.path());
        }
    }
    if (files.empty()) {
        throw std::runtime_error("no regular WAV, WAVE or RF64 files in " + directory.string());
    }
    // The directory prefix is identical. POSIX native strings compare as
    // unsigned bytes, without locale collation or case folding.
    std::sort(files.begin(), files.end(), [](const fs::path& a, const fs::path& b) {
        return a.native() < b.native();
    });
    return files;
}

fs::path batch_path(const fs::path& pattern, const fs::path& source) {
    const auto directory = pattern.parent_path();
    if (directory.string().find_first_of("{}") != std::string::npos) {
        throw std::invalid_argument("batch tokens are allowed only in the output filename");
    }
    const auto name = source.filename().string();
    const auto stem = source.stem().string();
    if (name.empty()) throw std::invalid_argument("missing batch source filename");
    const auto filename = pattern.filename().string();
    std::string_view rest(filename);
    std::string output;
    bool expanded = false;
    while (!rest.empty()) {
        const auto brace = rest.find_first_of("{}");
        output.append(rest.substr(0, brace));
        if (brace == std::string_view::npos) break;
        rest.remove_prefix(brace);
        const auto end = rest.find('}');
        const auto token = rest.substr(0, end == std::string_view::npos ? end : end + 1);
        if (token == "{name}") output += name;
        else if (token == "{stem}") output += stem;
        else throw std::invalid_argument("unknown batch token, expected {name} or {stem}");
        rest.remove_prefix(token.size());
        expanded = true;
    }
    if (!expanded) throw std::invalid_argument("batch output filename must include {name} or {stem}");
    if (output.empty() || output == "." || output == "..") {
        throw std::invalid_argument("invalid expanded batch output filename");
    }
    return directory / output;
}

}  // namespace sweepglass
