# Analyze a folder of recordings

[Quick start](../README.md) · [Options](options.md) · [Export index](exports.md)

From the project root, create one [measurement report](summary.md) for each bundled recording. The output names include the original extension, so `calls.wav` becomes `review-calls.wav.json`.

```sh
./sweepglass --batch examples --allow-float --window-ms 25 --hop-ms 10 \
  --fft auto --summary-file 'review-{name}.json' --batch-report collection.json --quiet
```

The examples include floating-point files, which explains `--allow-float`. Omit this switch if you expect integer PCM only. The [duration settings](input-guide.md#use-a-25-ms-window) are resolved afresh for every recording.

| Recording | Rate | Hann samples | FFT | Hop |
| --- | ---: | ---: | ---: | ---: |
| `calls.wav` | 16,000 Hz | 400 | 512 | 160 |
| `chords.wav` | 8,192 Hz | 204 | 256 | 82 |

## Check a collection without writing files

Use the same command from the project root with `--inspect` to plan all recordings. Use `--summary` to measure them. Both commands print one JSON object and create no output files.

```sh
./sweepglass --batch examples --allow-float --window-ms 25 --hop-ms 10 \
  --fft auto --inspect
./sweepglass --batch examples --allow-float --window-ms 25 --hop-ms 10 \
  --fft auto --summary
```

The [batch report](#read-one-batch-report) includes an extra field on each row. `plan` holds the normal [single-file inspection](input-guide.md#check-size-before-exporting), or `summary` holds the [measured results](summary.md). A failed or skipped file has `null` there. A comparison above the requested tolerance still has a summary. Inspection checks headers and requested settings without decoding samples, so damaged sample values can surface only when measurements start.

These modes use standard output for the complete document and standard error for diagnostics. They accept `--fail-fast`. Omit `--quiet`, `--force`, `--batch-report` and all output templates. When piping either command, check that the document is complete. Cancellation or a broken output stream can interrupt it. With ordinary file errors the document still finishes, and the process returns the [batch status](#handle-failures).

## Choose inputs and output names

`--batch DIR` takes the place of a single input path. Sweepglass visits regular files directly inside that directory whose final extension is `.wav`, `.wave` or `.rf64`, ignoring ASCII case. It skips symlinks and subdirectories. Processing order follows the original filename bytes. An empty selection is an error.

Put `{name}` or `{stem}` in **every per-recording output filename**. Use single quotes in a shell. For instance, `--peaks 'results/{stem}-peaks.csv' --png 'results/{stem}.png'` creates two files per recording under an existing `results` directory. The stem removes only the final extension, so `take.2.WAVE` becomes `take.2`. Use `{name}` when two files may share a stem. Multiple tokens are fine. The input name is inserted literally, even if it contains braces.

Keep directory names fixed. A `--reference` or `--noise-file` names one fixed recording for all jobs. Check that its sample rate and duration suit every comparison. Keep exported WAVs in a separate folder so later runs do not pick them up as new recordings. Single-input commands treat braces literally.

## Read one batch report

The command above also creates `collection.json`. See a [two-recording example](../examples/batch.json). The `files` array follows processing order. Each record gives a one-based `index`, the original `name` with its extension, `status`, `exit_code` and `error`. Valid Unicode names survive unchanged. An invalid UTF-8 byte becomes a replacement character, and `name_hex` then holds the entire original basename as lowercase hexadecimal bytes.

| Status | Exit code | Interpretation |
| --- | ---: | --- |
| `ok` | 0 | Completed |
| `error` | 1 | File or analysis failure, with a diagnostic |
| `usage` | 2 | Settings incompatible with this recording, with a diagnostic |
| `over_tolerance` | 3 | Completed comparison above the threshold |
| `skipped` | null | An earlier job triggered `--fail-fast` |

The `counts` object groups `error` and `usage` under `failed`. The top-level `exit_code` summarizes file results. For comparisons that only need pass or fail, combine `--batch-report`, `--reference` and `--check-error` and omit individual output templates.

`--batch-report` takes one fixed path without braces. The report is staged as jobs finish, then published once, even if some files failed. A failed initial file check, cancellation before report publication or report write error leaves any previous report in place. A failed report write can leave completed per-file exports. Always check the process status as well as the report.

## Handle failures

Before processing any audio, Sweepglass checks all expanded destinations against one another and against the inputs and references. A malformed template, missing destination directory, path collision or existing file without `--force` prevents the entire run. The original destination snapshots apply through publication, including for later recordings. Do not modify inputs or outputs during the run.

Each recording is analyzed separately. A bad WAV or incompatible option for one file normally leaves the rest of the batch running. `--fail-fast` stops after the first nonzero status, including a [comparison over tolerance](comparison-guide.md). Reports for a comparison over tolerance are still published. Completed files remain in place after subsequent errors or cancellation. Publication is [atomic per file](options.md).

Progress and totals go to standard output. `--quiet` hides progress but keeps errors on standard error. Use `--summary-file` for separate JSON exports. For one JSON document on standard output use [read-only batch mode](#check-a-collection-without-writing-files).

| Batch exit | Meaning |
| ---: | --- |
| 0 | All jobs completed within tolerance |
| 1 | A file, processing or resource error occurred |
| 2 | Usage error and no file or processing error |
| 3 | At least one comparison exceeded the limit, with no other errors |

A SIGINT or SIGTERM can also end the run with status 130 or 143.
