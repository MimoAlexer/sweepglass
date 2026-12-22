#include "batch.hpp"

#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <iterator>
#include <sstream>
#include <stdexcept>
#include <string>

namespace {
namespace fs = std::filesystem;
using sweepglass::Options;
using sweepglass::OutputSet;

class Scratch {
public:
    Scratch() {
        auto pattern = (fs::temp_directory_path() / "sweepglass batch jobs XXXXXX").string();
        if (!::mkdtemp(pattern.data())) throw std::runtime_error("cannot create temporary test directory");
        dir = pattern;
    }
    ~Scratch() {
        std::error_code error;
        fs::remove_all(dir, error);
    }
    fs::path dir;
};

class Diagnostics {
public:
    Diagnostics() : original_(std::cerr.rdbuf(log.rdbuf())) {}
    ~Diagnostics() { std::cerr.rdbuf(original_); }
    std::ostringstream log;
private:
    std::streambuf* original_;
};

void check(bool ok, const char* what) {
    if (!ok) throw std::runtime_error(what);
}

void put(const fs::path& path, const std::string& contents, bool append = false) {
    std::ofstream file(path, std::ios::binary | (append ? std::ios::app : std::ios::trunc));
    file << contents;
    file.close();
    check(file.good(), "cannot write batch fixture");
}

std::string get(const fs::path& path) {
    std::ifstream file(path, std::ios::binary);
    check(file.good(), "missing batch fixture");
    return {std::istreambuf_iterator<char>(file), std::istreambuf_iterator<char>()};
}

enum class Change { create, modify, replace_input };
std::string calls;

// The first callback runs after all three reservations and before b.wav
// begins. No threads, clock resolution or scheduling assumptions are needed.
template<Change change> int analyze(Options job, OutputSet& outputs, std::ostream&) {
    const auto dir = job.input.parent_path();
    const auto name = job.input.filename().string();
    calls += name;
    if (name == "a.wav") {
        if (change == Change::create) {
            put(dir / "b.features", "created later");
        } else if (change == Change::modify) {
            // A size change also works on filesystems with coarse timestamps.
            put(dir / "b.features", " then edited", true);
        } else {
            // Retain the old inode so creating a new file cannot reuse it.
            fs::rename(dir / "b.wav", dir / "original");
            put(dir / "b.wav", "new recording");
        }
    }
    outputs.open(job.peak_csv)->write("peaks " + name);
    outputs.open(job.feature_csv)->write("features " + name);
    outputs.commit();
    return 0;
}

template<Change change> void exercise(bool fail_fast) {
    Scratch scratch;
    const auto& dir = scratch.dir;
    for (const auto* source : {"c.wav", "b.wav", "a.wav"}) put(dir / source, source);
    put(dir / "a.peaks", "old");
    put(dir / "b.peaks", "unchanged sibling");
    if (change == Change::modify) put(dir / "b.features", "initial");

    Options options;
    options.batch = options.force = options.quiet = true;
    options.fail_fast = fail_fast;
    options.input = dir;
    options.peak_csv = dir / "{stem}.peaks";
    options.feature_csv = dir / "{stem}.features";
    calls.clear();
    {
        Diagnostics diagnostic;
        const int status = sweepglass::run_batch(options, analyze<change>);
        check(status == 1, "a changed batch file must cause an I/O failure");
        const auto text = diagnostic.log.str();
        check(text.find("b.wav") != std::string::npos &&
              text.find(change == Change::replace_input ? "input changed" : "output changed") !=
                  std::string::npos, "missing batch diagnostic");
    }

    const bool replaced = change == Change::replace_input;
    const auto visited = std::string("a.wav") + (replaced ? "" : "b.wav") + (fail_fast ? "" : "c.wav");
    check(calls == visited, "incorrect batch callbacks or order");
    check(get(dir / "a.peaks") == "peaks a.wav" && get(dir / "a.features") == "features a.wav",
          "first job should have committed both outputs");
    check(get(dir / "b.peaks") == "unchanged sibling", "failed job partially published");
    if (replaced) {
        check(get(dir / "original") == "b.wav" && get(dir / "b.wav") == "new recording",
              "replacement input identity");
        check(!fs::exists(dir / "b.features"), "replacement input was processed");
    } else {
        const auto expected = change == Change::modify ? "initial then edited" : "created later";
        check(get(dir / "b.features") == expected, "force overwrote changed output");
    }
    if (fail_fast) {
        check(!fs::exists(dir / "c.peaks") && !fs::exists(dir / "c.features"), "fail-fast ignored");
    } else {
        check(get(dir / "c.peaks") == "peaks c.wav" && get(dir / "c.features") == "features c.wav",
              "unaffected final job did not commit");
    }
    for (const auto& item : fs::directory_iterator(dir)) {
        check(item.path().filename().string().find(".sweepglass-") != 0, "staged output leaked");
    }
}
}  // namespace

int main() {
    for (bool fail_fast : {false, true}) {
        exercise<Change::create>(fail_fast);
        exercise<Change::modify>(fail_fast);
        exercise<Change::replace_input>(fail_fast);
    }
    std::cout << "Batch preflight execution tests passed\n";
}
