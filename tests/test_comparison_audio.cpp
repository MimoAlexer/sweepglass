#include "comparison_audio.hpp"

#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <iterator>
#include <limits>
#include <optional>
#include <stdexcept>
#include <vector>

namespace {
namespace fs = std::filesystem;
using namespace sweepglass;
using Samples = std::vector<double>;
using Bytes = std::vector<unsigned char>;

void check(bool ok, const char* message) {
    if (!ok) throw std::runtime_error(message);
}

template<class Fn> void reject(Fn op) {
    try { op(); } catch (const std::invalid_argument&) { return; }
    throw std::runtime_error("invalid comparison writer operation accepted");
}

struct Scratch {
    fs::path dir;
    Scratch() {
        auto pattern = (fs::temp_directory_path() / "sweepglass compare XXXXXX").string();
        if (!::mkdtemp(pattern.data())) throw std::runtime_error("cannot make test directory");
        dir = pattern;
    }
    ~Scratch() {
        std::error_code ec;
        fs::remove(dir / "pair.wav", ec);
        fs::remove(dir / "difference.wav", ec);
        fs::remove(dir, ec);
    }
};

std::uint64_t little(const Bytes& bytes, std::size_t offset, unsigned n) {
    std::uint64_t result = 0;
    while (n) result = (result << 8) | bytes.at(offset + --n);
    return result;
}

std::uint64_t bits(double x) {
    std::uint64_t word;
    std::memcpy(&word, &x, sizeof word);
    return word;
}

Bytes read_audio(const fs::path& path, unsigned channels, std::size_t count) {
    std::ifstream file(path, std::ios::binary);
    const Bytes bytes(std::istreambuf_iterator<char>(file), {});
    check(bytes.size() == 58 + channels * count * 8, "wrong WAV length");
    check(little(bytes, 20, 2) == 3 && little(bytes, 22, 2) == channels
          && little(bytes, 34, 2) == 64, "expected IEEE binary64");
    check(little(bytes, 46, 4) == count && little(bytes, 54, 4) == channels * count * 8,
          "wrong sample or byte count");
    return bytes;
}

void exercise(bool stereo, bool mono) {
    constexpr std::size_t count = 16413;
    Samples reference(count), input(count), half_error(count);
    for (std::size_t i = 0; i < count; ++i) {
        const auto a = static_cast<int>((i * 31) % 1025) - 512;
        const auto b = static_cast<int>((i * 23) % 1025) - 512;
        reference[i] = a / 512.0;
        input[i] = b / 512.0;
        half_error[i] = (b - a) / 1024.0;
    }
    const auto set = [&](std::size_t i, double r, double x, double d) {
        reference[i] = r;
        input[i] = x;
        half_error[i] = d;
    };
    const double tiny = std::numeric_limits<double>::denorm_min();
    set(0, 0., -0., -0.);
    set(1, -0., 0., 0.);
    set(2, 1., -1., -1.);
    set(4095, -1., 1., 1.);
    set(4096, -tiny, tiny, tiny);
    set(8191, tiny, -tiny, -tiny);
    set(8192, tiny, tiny, 0.);
    set(16384, .75, .75 + 0x1p-53, 0x1p-54);
    set(count - 1, -.125, .625, .375);

    Scratch scratch;
    const auto pair_path = scratch.dir / "pair.wav";
    const auto diff_path = scratch.dir / "difference.wav";
    std::vector<fs::path> paths;
    if (stereo) paths.push_back(pair_path);
    if (mono) paths.push_back(diff_path);
    OutputSet out(__FILE__, paths, false);
    std::optional<AudioWriter> pair, difference;
    AudioClip clip{0, count, 44100, 1, nullptr, CueSource::none, 0, WaveEncoding::float64};
    if (mono) difference.emplace(*out.open(diff_path), clip);
    clip.channels = 2;
    if (stereo) pair.emplace(*out.open(pair_path), clip);
    if (pair) reject([&] { ComparisonAudio invalid(&*pair, &*pair); });
    ComparisonAudio writer(pair ? &*pair : nullptr, difference ? &*difference : nullptr);
    writer.write(nullptr, nullptr, 0);
    reject([&] { writer.write(nullptr, input.data(), 1); });
    reject([&] { writer.write(reference.data(), nullptr, 1); });

    // One long read crosses both buffer sizes. Follow it with short reads.
    constexpr auto split = count - 10;
    writer.write(reference.data(), input.data(), split);
    writer.write(reference.data() + split, input.data() + split, 9);
    writer.write(reference.data() + count - 1, input.data() + count - 1, 1);
    if (pair) pair->finish(nullptr);
    if (difference) difference->finish(nullptr);
    out.commit();

    check(fs::exists(pair_path) == stereo && fs::exists(diff_path) == mono, "optional output");
    if (stereo) {
        const auto bytes = read_audio(pair_path, 2, count);
        for (std::size_t i = 0; i < count; ++i) {
            check(little(bytes, 58 + i * 16, 8) == bits(reference[i]), "left reference mismatch");
            check(little(bytes, 66 + i * 16, 8) == bits(input[i]), "right input mismatch");
        }
    }
    if (mono) {
        const auto bytes = read_audio(diff_path, 1, count);
        for (std::size_t i = 0; i < count; ++i) {
            check(little(bytes, 58 + i * 8, 8) == bits(half_error[i]), "signed half difference mismatch");
        }
    }
}
}  // namespace

int main() {
    reject([] { ComparisonAudio invalid(nullptr, nullptr); });
    exercise(true, true);
    exercise(true, false);
    exercise(false, true);
    std::cout << "binary64 comparison audio tests passed\n";
}
