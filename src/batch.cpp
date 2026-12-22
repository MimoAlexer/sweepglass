#include "batch.hpp"

#include "batch_paths.hpp"
#include "interrupt.hpp"
#include "json_text.hpp"

#include <iostream>
#include <memory>
#include <optional>
#include <set>
#include <sstream>
#include <string_view>
#include <stdexcept>
#include <utility>
#include <vector>

namespace sweepglass {
namespace fs = std::filesystem;
namespace {

using Identity = std::pair<dev_t, ino_t>;

Identity identity(const struct stat& info) {
    return {info.st_dev, info.st_ino};
}

Identity source_identity(const fs::path& path) {
    struct stat info{};
    if (::lstat(path.c_str(), &info) || !S_ISREG(info.st_mode)) {
        throw std::runtime_error("batch input changed: " + path.string());
    }
    return identity(info);
}

struct Job {
    fs::path input;
    Identity source;
    std::unique_ptr<OutputSet> outputs;
};

}  // namespace

// Each OutputSet has already checked its own destinations against its own
// source and any fixed references. Also protect every other source and
// output in the batch, including aliased directories and hard links.
class BatchReservations {
public:
    void protect(Identity source) { taken_.insert(source); }

    void reserve(const OutputSet& outputs) {
        for (const auto& file : outputs.files_) {
            if (!names_.emplace(identity(file.parent_id_), file.name_.native()).second) {
                throw std::runtime_error("batch outputs must have distinct paths: " +
                                         file.target_.string());
            }
            if (file.original_ && !taken_.insert(identity(*file.original_)).second) {
                throw std::runtime_error("batch output aliases an input or another output: " +
                                         file.target_.string());
            }
        }
    }

private:
    std::set<std::pair<Identity, std::string>> names_;
    std::set<Identity> taken_;
};

namespace {

std::vector<Job> prepare(const Options& options, std::unique_ptr<OutputSet>& report_files) {
    const auto sources = batch_inputs(options.input);
    std::vector<Job> jobs;
    jobs.reserve(sources.size());
    BatchReservations paths;
    for (const auto& source : sources) {
        check_interrupted();
        const auto id = source_identity(source);
        paths.protect(id);
        jobs.push_back({source, id, nullptr});
    }
    if (!options.batch_report.empty()) {
        report_files = std::make_unique<OutputSet>(
            sources.front(), std::vector<fs::path>{options.batch_report},
            options.force, options.noise_file, options.reference);
        paths.reserve(*report_files);
    }
    // Keep the actual preflight snapshots. Reconstructing OutputSet later
    // would allow --force to replace a file created during an earlier job.
    for (auto& job : jobs) {
        check_interrupted();
        const auto item = options.for_input(job.input);
        job.outputs = std::make_unique<OutputSet>(job.input, item.outputs(), item.force,
                                                  item.noise_file, item.reference);
        paths.reserve(*job.outputs);
    }
    return jobs;
}

struct Totals {
    std::size_t completed = 0, failed = 0, exceeded = 0;
    int failure = 0;

    std::size_t attempted() const { return completed + failed + exceeded; }
    int result() const { return failure ? failure : (exceeded ? 3 : 0); }
    void add(int status) {
        if (status == 0) ++completed;
        else if (status == 3) ++exceeded;
        else {
            ++failed;
            if (status == 1 || !failure) failure = status;
        }
    }
};

// File reports are staged, while read-only modes stream one document to
// stdout. Keep a single recording's plan or summary in memory at a time.
struct Report {
    Output* file;
    const char* field;  // "plan" or "summary" for stdout, null for a status file

    void write(std::string_view text) const {
        if (file) {
            file->write(text);
        } else {
            std::cout << text;
            if (!std::cout) throw std::runtime_error("cannot write batch JSON to standard output");
        }
    }

    void nested(std::string_view data) const {
        if (!field) return;
        write(", " + json_string(field) + ": ");
        if (data.empty()) {
            write("null");
            return;
        }
        while (!data.empty()) {
            const auto end = data.find('\n');
            write(data.substr(0, end));
            if (end == std::string_view::npos) break;
            data.remove_prefix(end + 1);
            if (!data.empty()) write("\n    ");
        }
    }
};

void report_row(const Report& out, std::size_t index, const fs::path& source,
                std::optional<int> status, const std::string& diagnostic = {},
                std::string_view data = {}) {
    const auto name = source.filename().string();
    const char* label = !status ? "skipped" : *status == 0 ? "ok" : *status == 3 ?
                        "over_tolerance" : *status == 2 ? "usage" : "error";
    if (index > 1) out.write(",");
    out.write("\n    {\"index\": " + std::to_string(index) + ", \"name\": " + json_string(name));
    if (!valid_utf8(name)) out.write(", \"name_hex\": \"" + hex_bytes(name) + "\"");
    out.write(", \"status\": " + json_string(label));
    out.write(", \"exit_code\": ");
    out.write(status ? std::to_string(*status) : "null");
    out.write(", \"error\": ");
    out.write(diagnostic.empty() ? "null" : json_string(diagnostic));
    out.nested(data);
    out.write("}");
}

void finish_report(const Report& out, const std::vector<Job>& jobs, const Totals& totals) {
    for (auto i = totals.attempted(); i < jobs.size(); ++i) {
        check_interrupted();
        report_row(out, i + 1, jobs[i].input, std::nullopt);
    }
    out.write("\n  ],\n  \"counts\": {\"total\": " + std::to_string(jobs.size()) +
              ", \"ok\": " + std::to_string(totals.completed) +
              ", \"failed\": " + std::to_string(totals.failed) +
              ", \"over_tolerance\": " + std::to_string(totals.exceeded) +
              ", \"skipped\": " + std::to_string(jobs.size() - totals.attempted()) +
              "},\n  \"exit_code\": " + std::to_string(totals.result()) + "\n}\n");
}

int execute_batch(const Options& options, AnalyzeFile analyze) {
    std::unique_ptr<OutputSet> report_files;
    auto jobs = prepare(options, report_files);
    const bool to_stdout = options.inspect || options.summary;
    std::optional<Report> report;
    if (report_files || to_stdout) {
        report = Report{report_files ? report_files->open(options.batch_report) : nullptr,
                        options.inspect ? "plan" : options.summary ? "summary" : nullptr};
        report->write("{\n  \"version\": " + json_string(version) + ",\n  \"files\": [");
    }
    Totals totals;
    for (auto& job : jobs) {
        check_interrupted();
        const auto name = json_string(job.input.filename().string());
        const auto index = totals.attempted() + 1;
        int status = 0;
        std::string diagnostic;
        std::ostringstream data;
        try {
            if (source_identity(job.input) != job.source) throw std::runtime_error("input changed since preflight");
            status = analyze(options.for_input(job.input), *job.outputs, data);
        } catch (const UsageError& error) {
            status = 2;
            diagnostic = error.what();
        } catch (const std::bad_alloc&) {
            throw;
        } catch (const std::exception& error) {
            status = 1;
            diagnostic = error.what();
        }
        // Release staging files and directory handles before the next job.
        job.outputs.reset();
        totals.add(status);
        if (report) {
            const bool complete = status == 0 || status == 3;
            report_row(*report, index, job.input, status, diagnostic,
                       to_stdout && complete ? data.str() : std::string{});
        }
        if (status != 0 && status != 3) {
            std::cerr << "sweepglass: " << name << " " << json_string(diagnostic) << '\n';
        }
        if (!options.quiet && !to_stdout) {
            std::cout << "[" << index << "/" << jobs.size() << "] " << name << " "
                      << (status == 0 ? "ok" : status == 3 ? "over tolerance" : "failed") << '\n';
        }
        if (status && options.fail_fast) break;
    }
    if (report) {
        finish_report(*report, jobs, totals);
        if (report_files) report_files->commit();
        else if (!std::cout.flush()) throw std::runtime_error("cannot write batch JSON to standard output");
    }
    if (!options.quiet && !to_stdout) {
        std::cout << "Batch complete, " << totals.completed << " ok, " << totals.failed << " failed, "
                  << totals.exceeded << " over tolerance, "
                  << jobs.size() - totals.attempted() << " skipped\n" << std::flush;
        if (!std::cout) throw std::runtime_error("cannot write batch progress");
    }
    return totals.result();
}

}  // namespace

int run_batch(const Options& options, AnalyzeFile analyze) {
    try {
        return execute_batch(options, analyze);
    } catch (const UsageError&) {
        throw;
    } catch (const std::bad_alloc&) {
        throw;
    } catch (const std::exception& error) {
        // Preflight and report I/O can embed untrusted filename bytes.
        throw std::runtime_error("batch failed: " + json_string(error.what()));
    }
}

}  // namespace sweepglass
