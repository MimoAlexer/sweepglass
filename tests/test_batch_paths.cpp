#include "batch_paths.hpp"

#include <cstdlib>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <string>

namespace {
namespace fs = std::filesystem;
using sweepglass::batch_inputs;
using sweepglass::batch_path;

class Scratch {
public:
    Scratch() {
        auto pattern = (fs::temp_directory_path() / "sweepglass batch XXXXXX").string();
        if (!::mkdtemp(pattern.data())) throw std::runtime_error("cannot create temporary test directory");
        dir = pattern;
    }
    ~Scratch() {
        std::error_code error;
        fs::remove_all(dir, error);
    }
    fs::path dir;
};

void check(bool ok, const char* what) {
    if (!ok) throw std::runtime_error(what);
}

template<class Error, class Fn> void reject(Fn operation) {
    try { operation(); } catch (const Error&) { return; }
    throw std::runtime_error("invalid batch path accepted");
}

void touch(const fs::path& path) {
    std::ofstream file(path, std::ios::binary);
    if (!file) throw std::runtime_error("cannot create test fixture");
}

void discovery(const fs::path& dir) {
    reject<std::runtime_error>([&] { batch_inputs(dir / "missing"); });
    reject<std::runtime_error>([&] { batch_inputs(dir); });
    fs::create_directory(dir / "folder.wav");
    touch(dir / "folder.wav" / "nested.wav");
    for (const auto* ignored : {"notes.txt", "take.wav.part", "no extension", "almost.wavx", ".wav"}) {
        touch(dir / ignored);
    }
    fs::create_symlink("absent", dir / "dangling.wav");
    fs::create_symlink("notes.txt", dir / "alias.wave");
    fs::create_directory_symlink("folder.wav", dir / "directory.rf64");
    reject<std::runtime_error>([&] { batch_inputs(dir); });
    reject<std::runtime_error>([&] { batch_inputs(dir / "notes.txt"); });

    // Expected POSIX byte order. Include a non-UTF-8 byte as well as
    // valid UTF-8, and create the entries in the opposite order.
    const std::vector<fs::path> names{
        ".hidden.WAV", "01 first.Wav", "A take.WaVe", "Z.RF64", "a.v1.WAV", "a.v1.wave",
        "file{stem}.rF64", "{name}.wav", "\x80.wav", u8"écho.wav", u8"音.WaVe"};
    for (auto it = names.rbegin(); it != names.rend(); ++it) touch(dir / *it);
    fs::create_symlink(names.front(), dir / "audio-link.WAV");
    const auto actual = batch_inputs(dir);
    check(actual.size() == names.size(), "batch discovery count");
    for (std::size_t i = 0; i < names.size(); ++i) {
        check(actual[i] == dir / names[i], "batch discovery path or byte order");
    }
    // {name} can distinguish two sources that would collide using {stem}.
    check(batch_path("{stem}.csv", actual[4]) == batch_path("{stem}.csv", actual[5]),
          "same stem");
    check(batch_path("{name}.csv", actual[4]) != batch_path("{name}.csv", actual[5]),
          "complete names");
}

void expand(const fs::path& dir) {
    const auto source = dir / "sub folder" / u8"Été take.v3.WAV";
    check(batch_path("{name}", source) == u8"Été take.v3.WAV", "filename only");
    check(batch_path("{stem}.svg", source) == u8"Été take.v3.svg", "final extension only");
    const auto folder = dir / "absent output";
    const auto result = batch_path(folder / "{stem}+{name}{stem}.csv", source);
    check(result == folder / u8"Été take.v3+Été take.v3.WAVÉté take.v3.csv", "repeated mixed tokens");
    check(!fs::exists(folder), "expansion created a directory");
    check(batch_path("plot-{stem}.svg", dir / "a{stem}{name}.RF64") == "plot-a{stem}{name}.svg",
          "source tokens were re-expanded");
    check(batch_path("{name}-{stem}", dir / "a}b{.wav") == "a}b{.wav-a}b{", "literal source braces");
    check(batch_path("safe-{stem}", "..wav") == "safe-.", "safe final dot");
    check(batch_path("{stem}.csv", "\x80.wav") == "\x80.csv", "raw source bytes");
    for (const auto* pattern : {"", "fixed.csv", "out/", "{file}.csv", "{Stem}", "{}", "{{name}}",
                                "{stem}{ext}", "{name}}", "{name}{", "x}{stem}", "{stem",
                                "x/{stem}/fixed.csv", "{name}/x-{stem}", "dir{bad}/{name}",
                                "bad}/x-{name}", "{name}/"}) {
        reject<std::invalid_argument>([&] { batch_path(pattern, source); });
    }
    reject<std::invalid_argument>([] { batch_path("{name}", "folder/"); });
    reject<std::invalid_argument>([] { batch_path("{stem}", "..wav"); });
    reject<std::invalid_argument>([] { batch_path("{stem}", "...wav"); });
    reject<std::invalid_argument>([] { batch_path(".{stem}", "..wav"); });
}
}  // namespace

int main() {
    Scratch scratch;
    discovery(scratch.dir);
    expand(scratch.dir);
    std::cout << "Batch input and output path tests passed\n";
}
