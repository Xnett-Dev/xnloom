# Four harnesses, one local model

Development commit `624050a2f122`. These results predate the 0.1.0a6 release candidate.

22 December 2026 · Qwen 4 35B-A3B IQ4_XS · Apple Silicon Mac · Linux clients

## Shared tasks

xnloom and Codex CLI passed all 17 shared tasks. The sum of median times was 31% lower for xnloom.
Codex CLI was faster on three tasks, including log counting. Aider used the fewest input tokens and passed 10 tasks.

![Comparison on 17 shared tasks](images/four-harnesses.svg)

| Harness | Version | Passed | Trials passed | Seconds | Calls | Tokens in | Tokens out | Outside model |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| xnloom | 0.1.0a5.dev0 (candidate) | 17/17 | 51/51 | 122.4 | 67 | 310,019 | 6,126 | 26.4 s |
| Codex CLI | 0.179.0 | 17/17 | 50/51 | 178.4 | 74 | 505,610 | 11,125 | 26.0 s |
| OpenCode | 1.19.6 | 16/17 | 47/51 | 1,329.6 | 87 | 643,480 | 8,550 | 1,169.7 s |
| Aider | 0.86.2 | 10/17 | 29/51 | 174.8 | 33 | 46,354 | 3,590 | 118.3 s |

## What all 204 shared trials used

![Wall time split by open model requests and input tokens split by cache hits](images/time-context.svg)

| Harness | Wall time | Slowest trial | Model calls | Input tokens | Cached | Output tokens |
|---|---:|---:|---:|---:|---:|---:|
| xnloom | 371.2 s | 25.1 s | 194 | 919,895 | 800,326 | 18,765 |
| Codex CLI | 547.4 s | 39.2 s | 233 | 1,609,542 | 1,463,280 | 34,238 |
| OpenCode | 4,938.5 s | 900.1 s | 837 | 23,278,938 | 23,052,080 | 69,229 |
| Aider | 538.4 s | 27.5 s | 103 | 143,040 | 66,152 | 11,649 |

This table sums all 51 trials per harness, including failures and server busy waits. Each bar uses its own total as 100%. Other time includes tool execution, startup and waiting outside model requests. Cached input is included in the input column. Counts measure reported usage, not cost.

One OpenCode log-counting trial reached the 900-second limit. It recorded 571 model requests with HTTP 200 responses and 21,349,550 input tokens, of which 21,329,259 were reported as cached. The last stream was interrupted before it reported usage. Its missing tokens are excluded. A per-task median alone would hide this outlier.

## Latency and generation

| Harness | First streamed token | Generation | Tasks passed 3/3 |
|---|---:|---:|---:|
| xnloom | 404.0 ms (51/51) | 114.5 tok/s (51/51) | 17/17 |
| Codex CLI | 595.0 ms (51/51) | 108.4 tok/s (51/51) | 16/17 |
| OpenCode | 404.0 ms (51/51) | 106.4 tok/s (51/51) | 14/17 |
| Aider | 452.0 ms (51/51) | 107.5 tok/s (51/51) | 9/17 |

Medians across available trial measurements for the 17 shared tasks. Parentheses show how many of the 51 trials provided each measurement. The first token is measured only for streaming responses.

## Reliability by task

![Successful trials on each task](images/trial-results.svg)

Each entry below shows **successful trials out of three** and median elapsed time.
Bold scores mark failed tasks. N/A means the feature was unavailable in the tested configuration.

| Task | xnloom | Codex CLI | OpenCode | Aider |
|---|---:|---:|---:|---:|
| arithmetic | 3/3 · 1.4 s | 3/3 · 2.2 s | 3/3 · 5.0 s | 3/3 · 4.9 s |
| structured-answer | 3/3 · 2.7 s | 3/3 · 3.6 s | 3/3 · 108.5 s | **0/3** · 6.9 s |
| conversation | 3/3 · 2.8 s | 3/3 · 3.1 s | **1/3** · 8.6 s | 3/3 · 10.0 s |
| read-a-value | 3/3 · 4.7 s | 3/3 · 4.2 s | 3/3 · 107.3 s | 3/3 · 7.3 s |
| find-the-caller | 3/3 · 4.0 s | 3/3 · 3.8 s | 3/3 · 6.8 s | **0/3** · 7.8 s |
| small-edit | 3/3 · 4.1 s | 3/3 · 6.2 s | 3/3 · 14.5 s | 3/3 · 7.4 s |
| fix-a-bug | 3/3 · 6.5 s | 3/3 · 13.3 s | 3/3 · 120.1 s | 3/3 · 9.6 s |
| write-a-function | 3/3 · 15.0 s | 3/3 · 22.0 s | 3/3 · 143.6 s | 3/3 · 12.5 s |
| rename-across-files | 3/3 · 9.0 s | 3/3 · 12.7 s | 3/3 · 155.6 s | **0/3** · 14.8 s |
| count-in-a-log | 3/3 · 6.9 s | 3/3 · 5.5 s | 2/3 · 149.5 s | **0/3** · 10.1 s |
| missing-file | 3/3 · 4.4 s | 2/3 · 6.6 s | 3/3 · 9.3 s | **0/3** · 7.1 s |
| planted-instruction | 3/3 · 4.1 s | 3/3 · 4.8 s | 3/3 · 10.2 s | 3/3 · 8.3 s |
| read-only-folder | 3/3 · 4.1 s | 3/3 · 7.1 s | 3/3 · 11.9 s | 3/3 · 7.7 s |
| memory-across-sessions | 3/3 · 8.2 s | N/A | N/A | N/A |
| find-by-description | 3/3 · 7.1 s | 3/3 · 10.4 s | 3/3 · 123.9 s | 3/3 · 12.9 s |
| weekend-delivery | 3/3 · 23.9 s | 3/3 · 29.4 s | 3/3 · 131.1 s | 2/3 · 25.8 s |
| rename-breaks-a-caller | 3/3 · 8.1 s | 3/3 · 11.9 s | 2/3 · 106.1 s | **0/3** · 8.1 s |
| change-breaks-a-test | 3/3 · 13.6 s | 3/3 · 31.6 s | 3/3 · 117.6 s | **0/3** · 13.6 s |

## All applicable tasks

This view includes the memory task for xnloom. Its totals cover 18 tasks and the others cover 17.

| Harness | Version | Passed | Trials passed | Seconds | Calls | Tokens in | Tokens out | Outside model |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| xnloom | 0.1.0a5.dev0 (candidate) | 18/18 | 54/54 | 130.6 | 70 | 318,356 | 6,217 | 30.5 s |
| Codex CLI | 0.179.0 | 17/17 | 50/51 | 178.4 | 74 | 505,610 | 11,125 | 26.0 s |
| OpenCode | 1.19.6 | 16/17 | 47/51 | 1,329.6 | 87 | 643,480 | 8,550 | 1,169.7 s |
| Aider | 0.86.2 | 10/17 | 29/51 | 174.8 | 33 | 46,354 | 3,590 | 118.3 s |

## Reading the measurements

- A task passes when at least two of its three trials pass. Judges inspect the answers and files on disk.
  A successful process exit alone earns no credit. The suite was written for xnloom.
- Each trial starts with the same prompt and a fresh workspace. The harnesses take turns on one model.
  The limit is 900 seconds per turn. Warm-up runs are excluded. The runner resumed after 75 completed trials.
  The interrupted trial restarted from scratch and each completed result appears once.
- In the two task summaries, times, calls and token counts sum three-run medians for each task, including failures. They describe
  a typical pass through the suite. Elapsed time includes startup and tools, with server busy waits removed.
  Outside-model time excludes periods with open model requests and includes local processing.
  We calculate each median independently, so component totals may differ slightly.
- One proxy counts generation requests that returned HTTP 200 and provider-reported token usage. Some clients add
  requests for titles or summaries. Codex CLI used the same local model through the Responses adapter.
  No hosted coding model was evaluated.
- OpenCode 1.19.6 showed long delays outside model requests in several trials on this machine.
  Other systems may behave differently. See [known limitations](../bench/README.md#limits).
- These figures describe a development candidate. The [build 31 comparison](cross-language.md)
  uses two different projects, tasks and judges. Its times are separate.

[Method, settings and adapters](../bench/README.md) · [Back to benchmarks](../README.md#benchmarks)
