#pragma once

#include <filesystem>
#include <vector>

namespace sweepglass {

// Direct regular WAV, WAVE and RF64 children, sorted by filename bytes.
// Do not follow symbolic links encountered in the directory.
std::vector<std::filesystem::path> batch_inputs(const std::filesystem::path& directory);

// Expand {name} and {stem} in the final component only. Source bytes stay
// literal, including any braces. This function does not open any files.
std::filesystem::path batch_path(const std::filesystem::path& pattern,
                                 const std::filesystem::path& source);

}  // namespace sweepglass
