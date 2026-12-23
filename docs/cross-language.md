# Cross-language editing benchmark

Development commit `624050a2f122` compared with build 31 (`57c25b93ffcb`). These results predate the 0.1.0a6 release candidate.

**22 December 2026** · Python and TypeScript · Three runs per task and version

![Median time, tool calls, input tokens and all six paired trial times for build 31 and the development candidate](images/cross-language.svg)

## Results

| Measure | Build 31 | Development candidate |
|---|---:|---:|
| Independent checks passed | 6/6 | 6/6 |
| Assistant test runs confirmed | 5/6 | 6/6 |
| Median elapsed time per task | 26.75 s | 13.40 s |
| Total elapsed time | 296.2 s | 91.4 s |
| Tool calls | 135 | 57 |
| Failed tool calls | 15 | 6 |
| Model calls | 90 | 44 |
| Input tokens, including cached tokens | 948,825 | 323,417 |
| Input tokens after subtracting reported cache hits | 148,619 | 41,764 |
| Output tokens | 11,016 | 5,358 |

## Every timed run

Each cell shows **seconds / tool calls**. Lower is better for both measures.

| Task | Round | Build 31 | Candidate |
|---|---:|---:|---:|
| xnloom session search | 1 | 25.9 / 17 | 12.7 / 8 |
| xnloom session search | 2 | 28.8 / 21 | 14.1 / 10 |
| xnloom session search | 3 | 27.6 / 19 | 20.4 / 11 |
| LayerSmith build limits | 1 | 179.2 / 57 | 12.0 / 8 |
| LayerSmith build limits | 2 | 16.2 / 10 | 11.7 / 8 |
| LayerSmith build limits | 3 | 18.5 / 11 | 20.5 / 12 |

The slowest run alternated between two mistakes in the limits for stored builds before passing.
Excluding the first round for both versions leaves 91.1 seconds for build 31 and 66.7 seconds for the candidate,
a 27% reduction. In the last LayerSmith round the candidate took two seconds longer.

## What changed in the tasks

- **xnloom** (125 source files, about 25,100 lines). Normalize whitespace before searching stored sessions and
  before encoding the query in the client. Keep URL escaping and the archive filter intact.
- **LayerSmith** (158 source files, about 36,700 lines). Set the default build count to 75 and clamp it to 1–200
  in both the API and client. Preserve the server's limit of 2,000 for stored builds.

## How we checked the work

Both versions used Qwen 4 35B-A3B IQ4_XS locally on an Apple Silicon Mac. Tools ran in isolated workspaces
on a separate Linux host. Each trial started with a fresh source snapshot. The prompt named the files,
specified the behavior and supplied a test command. Both tasks required changes to Python and TypeScript.

The independent check required changes in both target files, no other file changes and a second test with extra
edge cases. It exercised the edited Python functions with mock storage and the client expressions in Node.
The test driver expected the relevant client expressions on one line. Unmodified sources failed and reference
edits passed. These focused checks do not cover full application builds.

We counted assistant tests separately using the command, exit status and success output after the last edit.
Two build 31 search runs included a directory change before the test, which we confirmed manually. The third
LayerSmith run on build 31 passed independently, but we could not confirm the assistant's own test.

We ran build 31 first in rounds one and three, and the candidate first in round two. Elapsed times include
the independent check and exclude model warm-up. Medians use individual task times. Counts sum all six trials
per version, including repeated context. Cache reuse and concurrent local tests may affect timings.

The candidate includes several harness changes, including grouped filename lookup and language-specific diagnostics.
This small comparison cannot isolate their individual effects or predict performance on other projects.
The [18-task comparison](../README.md#four-harnesses-on-18-tasks) uses a different suite and scoring method.
