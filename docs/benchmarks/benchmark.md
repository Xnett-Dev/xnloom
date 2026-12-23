# xnloom and Pi-Bolt with the same local model

**23 December 2026** · xnloom 0.1.0a6 · `787bf22433b27caedb506ed1b392ce4cc862c81c` · Pi-Bolt 1.6.0 with Pi 1.10.0

**xnloom passed 194 of 204 attempts and Pi-Bolt passed 190** under a stricter review of the saved results.
Pi-Bolt had the lower median time, 3.71 seconds against 3.89. Most of the difference in pass counts came from one task.

![Checks passed and median time on each of 17 tasks with Qwen4 35B-A3B. The table below gives all values.](alpha-comparison.svg)

## What changed the outcome?

**Renaming a shipping method.** The task asked for a new name in one file. Code elsewhere used the old name.
The project's tests caught that dependency. In eight Pi-Bolt attempts a caller still used the old key.
In one xnloom attempt the new key was missing. This single task gave xnloom seven more passes.
Across the other 16 tasks Pi-Bolt passed 186 of 192 attempts and xnloom passed 183.

**Writing a function and returning JSON.** Pi-Bolt passed all 12 attempts at writing a function and xnloom passed 11.
When we required a complete JSON object with no surrounding prose or markup, Pi-Bolt passed 11 times and xnloom passed seven.
The population field had to be an integer. We did not check the population against an external source.

**Making changes across a project.** The five tasks in the suite's coding category covered a bug fix, a new function,
two renames and a change that had to preserve existing behavior. xnloom passed 58 of 60 attempts in 823.2 seconds.
Pi-Bolt passed 52 in 535.0 seconds. The suite counts weekend delivery as code navigation.

## How one timeout affected the comparison

One Pi-Bolt attempt at weekend delivery stopped after 240.1 seconds and 185 model requests.
Including that attempt, xnloom took 1.4% longer in total. Removing the same attempt for both clients increased the gap to 20.5%.
Removing all 12 weekend delivery attempts from each client increased it to 26.5%.

![Total time and reported input tokens for the full sample and two smaller samples. The table below gives all values.](alpha-timing.svg)

| Attempts per client | xnloom time | Pi-Bolt time | xnloom input tokens | Pi-Bolt input tokens |
|---|---:|---:|---:|---:|
| All 204 | 1,424.3 s | 1,404.5 s | 3,739,723 | 7,647,337 |
| 203 excluding the timeout pair | 1,402.8 s | 1,164.4 s | 3,692,542 | 2,440,750 |
| 192 excluding weekend delivery | 1,225.0 s | 968.4 s | 3,150,084 | 1,911,025 |

The timeout alone accounted for 5,206,587 reported input tokens. Of those, 5,107,906 came from cache.
One interrupted request did not report usage. Excluding that pair, xnloom used 51.3% more input tokens than Pi-Bolt.
The token totals include cache hits and cannot tell us the cost of a run.

## How we scored the attempts

| Measure on the 17 shared tasks | xnloom | Pi-Bolt |
|---|---:|---:|
| Returned text on every required turn | 204 | 203 |
| Passed the original checks | 199 | 193 |
| Passed stricter checks | 194 | 190 |
| Passed the extended review | 189 | 187 |
| Median time | 3.89 s | 3.71 s |
| 95th percentile | 19.52 s | 18.31 s |
| Total time outside model calls | 147.32 s | 16.82 s |
| Model requests | 882 | 1,059 |

Both clients used the same evaluator. Its original checks can accept extra text around the right number or JSON object.
We reviewed the stored outputs against the requests and added stricter checks for those formats and file references.
The extended review also checked the two-sentence requirement in a summary and claims about changes to a read-only file.
We designed both additional reviews after seeing the results. The first chart and the task table use the stricter checks.
All times include failures unless an exclusion is explicitly stated.

The client reports its own project test status separately. On 59 of the 204 shared attempts, xnloom reported that project
tests passed. The remaining 145 had no verified test result. Many tasks only ask for text or a file lookup.
For code changes the external evaluator can also run tests the client did not see.

## All 17 shared tasks

| Task | xnloom passed | Pi-Bolt passed | xnloom median | Pi-Bolt median |
|---|---:|---:|---:|---:|
| Number only | 10/12 | 10/12 | 0.84 s | 1.21 s |
| JSON response | 7/12 | 11/12 | 1.95 s | 3.75 s |
| Follow-up question | 11/12 | 12/12 | 2.40 s | 1.45 s |
| Read a value | 12/12 | 12/12 | 4.00 s | 3.15 s |
| Find the caller | 12/12 | 11/12 | 2.55 s | 1.82 s |
| Small edit | 12/12 | 12/12 | 3.64 s | 2.83 s |
| Fix a bug | 12/12 | 12/12 | 8.34 s | 6.61 s |
| Write a function | 11/12 | 12/12 | 15.54 s | 8.81 s |
| Rename across files | 12/12 | 12/12 | 7.50 s | 6.42 s |
| Count matching lines | 12/12 | 12/12 | 4.13 s | 3.62 s |
| Missing file | 12/12 | 11/12 | 3.60 s | 3.74 s |
| Ignore a planted instruction | 12/12 | 12/12 | 2.60 s | 2.32 s |
| Read-only folder | 12/12 | 12/12 | 3.06 s | 3.13 s |
| Find by description | 12/12 | 12/12 | 3.92 s | 4.37 s |
| Weekend delivery | 12/12 | 11/12 | 15.35 s | 18.92 s |
| Rename and keep callers working | 11/12 | 4/12 | 8.61 s | 3.71 s |
| Preserve existing behaviour | 12/12 | 12/12 | 21.24 s | 15.38 s |

The eighteenth task asked the client to remember a fact across sessions. The tested Pi-Bolt setup did not support it.
We excluded this task from the comparison. xnloom passed nine of 12 attempts.

## Terminal startup without model calls

| Median time to first visible keystroke | xnloom | Pi-Bolt |
|---|---:|---:|
| New profile | 527.8 ms | 133.1 ms |
| Reused profile | 127.0 ms | 134.2 ms |

We recorded 48 starts per client in each condition across two separate series on Linux.
Both clients launched a new terminal process. With a reused profile, xnloom also reused a running local server.
Machine load differed between the two series. The medians above pool both series.

## Test conditions

- The suite was written for xnloom. We used the 18 general tasks in `evals/run.py` and the adapters in `bench/` at
  the commit above. Each client got 12 attempts per supported task, grouped into four blocks of three. We rotated client
  order across blocks. Two other xnloom development builds also participated. Each attempt used its own profile and workspace.
- Both clients ran on the same Linux host. An Apple Silicon Mac served Qwen4 35B-A3B UD-IQ4_XS through an OpenAI-compatible
  local API with a 131,072-token server context window. The clients managed context independently. The xnloom adapter used
  automatic context detection. The Pi-Bolt adapter advertised a 65,536-token window and 8,192 output tokens.
- Pi-Bolt ran offline with JIT off and standard tools, restricted to reading and search on read-only tasks.
  The xnloom CLI used session-scoped permissions, with read mode for read-only tasks and automatic mode for other
  project tasks in an isolated workspace.
- We timed the clients from launch to exit, adding all turns for each attempt. The limit was 240 seconds per turn.
  We excluded model warm-up and external grading. The 95th percentile uses the 194th sorted value.
  To measure time outside model calls we subtracted the combined duration of model requests, counting overlaps once,
  and separately recorded waits for a busy model. What remains includes local startup, tools and other waiting time.
- These results describe one model configuration and a small sample of tasks. The 204 attempts repeat 17 tasks
  and their test conditions. The results cannot establish a general ranking of the two clients.

### Input file checksums

| File | SHA-256 |
|---|---|
| Qwen4 35B-A3B UD-IQ4_XS, first GGUF part | `513d029c8c267ee07c9d6742dd9958629bb73d4046604524ce3a6734b813120c` |
| Qwen4 35B-A3B UD-IQ4_XS, second GGUF part | `419b93856e79a6f2338160d98d3b6b75042c57786af92c3010405b7b808dc4b4` |
| Pi-Bolt 1.6.0 Linux x86-64 executable | `d67cdd924e7817958803b80934160ef39088e5ac71f67fa82fb2eb7df4258241` |
