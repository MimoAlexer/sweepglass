#include "batch.hpp"

#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <iterator>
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

constexpr auto report_name = "batch results.json";
enum class Change { none, create, edit };

// The first job changes the report path at a deterministic point after
// reservation. The second job verifies that the final report is still
// unpublished. Both per-recording outputs must survive a report error.
template<Change change> int analyze(Options job, OutputSet& outputs, std::ostream&) {
    check(job.batch_report.empty(), "fixed report leaked into per-recording options");
    const auto name = job.input.filename().string();
    const auto report = job.input.parent_path() / report_name;
    if (name == "a.wav") {
        if (change == Change::create) {
            check(!fs::exists(report), "report appeared before first job");
            put(report, "created after preflight");
        } else if (change == Change::edit) {
            check(get(report) == "original", "original report changed before first job");
            // A size change is observable even at coarse timestamp resolution.
            put(report, " plus edits", true);
        }
    } else if (change == Change::create) {
        check(get(report) == "created after preflight", "late report overwritten before last job");
    } else if (change == Change::edit) {
        check(get(report) == "original plus edits", "edited report overwritten before last job");
    } else if (fs::exists(report)) {
        check(get(report) == "original", "report published before last job");
    }
    outputs.open(job.peak_csv)->write("export " + name);
    outputs.commit();
    return 0;
}

template<Change change> void exercise(bool existing, bool force) {
    Scratch scratch;
    const auto& dir = scratch.dir;
    put(dir / "b.wav", "second");
    put(dir / "a.wav", "first");
    const auto report = dir / report_name;
    if (existing) put(report, "original");
    Options options;
    options.batch = options.quiet = true;
    options.force = force;
    options.input = dir;
    options.peak_csv = dir / "{stem}.peaks";
    options.batch_report = report;

    int status = -1;
    std::string error;
    try {
        status = sweepglass::run_batch(options, analyze<change>);
    } catch (const std::runtime_error& failure) {
        error = failure.what();
    }

    if (existing && !force) {
        check(!error.empty() && get(report) == "original", "existing report must block preflight");
        check(!fs::exists(dir / "a.peaks") && !fs::exists(dir / "b.peaks"), "preflight ran a job");
    } else {
        check(get(dir / "a.peaks") == "export a.wav" && get(dir / "b.peaks") == "export b.wav",
              "recording exports were not committed independently");
        const auto text = get(report);
        if (change == Change::none) {
            check(error.empty() && status == 0, "successful batch report status");
            const auto first = text.find("a.wav"), last = text.find("b.wav");
            const auto counts = text.find("\"counts\"");
            const auto end = text.find_last_not_of(" \t\r\n");
            check(first < last && last < counts && counts != std::string::npos &&
                  text.find("\"exit_code\"", counts) != std::string::npos && text.at(end) == '}',
                  "incomplete or unordered report");
        } else {
            check(status == -1 && error.find(report_name) != std::string::npos,
                  "report conflict did not throw an identifiable error");
            check(text == (change == Change::create ? "created after preflight" : "original plus edits"),
                  "conflicting report contents were overwritten");
        }
    }
    for (const auto& item : fs::directory_iterator(dir)) {
        check(item.path().filename().string().find(".sweepglass-") != 0, "report staging file leaked");
    }
}
}  // namespace

int main() {
    exercise<Change::none>(false, false);
    exercise<Change::none>(true, true);
    exercise<Change::none>(true, false);
    exercise<Change::create>(false, false);
    exercise<Change::create>(false, true);
    exercise<Change::edit>(true, true);
    std::cout << "Batch report execution tests passed\n";
}
