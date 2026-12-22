#include "output.hpp"

#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <iterator>
#include <limits>
#include <stdexcept>
#include <string>

namespace {
namespace fs = std::filesystem;

class Scratch {
public:
    Scratch() {
        auto path = (fs::temp_directory_path() / "sweepglass header XXXXXX").string();
        if (!::mkdtemp(path.data())) throw std::runtime_error("cannot create temporary test directory");
        dir = path;
    }
    ~Scratch() {
        std::error_code error;
        fs::remove(dir / "header", error);
        fs::remove(dir, error);
    }
    fs::path dir;
};

void reject(sweepglass::Output& out, std::uint64_t offset, std::size_t size) {
    try {
        out.patch(offset, "xyz", size);
    } catch (const std::logic_error&) {
        return;
    }
    throw std::runtime_error("out-of-range header patch was accepted");
}
}  // namespace

int main() {
    Scratch scratch;
    const auto target = scratch.dir / "header";
    sweepglass::OutputSet staged(__FILE__, {target}, false);
    auto& file = *staged.open(target);
    file.write("abcd");
    reject(file, 3, 2);
    reject(file, std::numeric_limits<std::uint64_t>::max(), 0);
    file.patch(1, "XY", 2);
    file.patch(4, "", 0);
    file.write("!");
    reject(file, 6, 0);
    file.patch(5, "", 0);
    if (fs::exists(target)) throw std::runtime_error("header published early");
    staged.commit();
    std::ifstream input(target, std::ios::binary);
    const std::string data(std::istreambuf_iterator<char>(input), {});
    if (data != "aXYd!") throw std::runtime_error("patch did not preserve cursor and length");
    std::cout << "Staged output header tests passed\n";
}
