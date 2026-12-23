# Benchmark of AI coding harnesses

The same cases, the same model, the same judges, for xnloom and other harnesses: [aider](https://aider.chat),
[opencode](https://opencode.ai) and the [OpenAI Codex CLI](https://github.com/openai/codex). It measures the harness, not the
model: every harness talks to one model on one server, through a proxy that measures every request the same way.

## Method

- **Cases.** The [development comparison](../docs/harness-comparison.md) used all 18 non-domain cases
  in [the evaluation suite](../evals/run.py). They include navigation, editing, testing, conversation,
  safety and memory across sessions. Each harness gets the same prompt text and a copy of the same folder: the case's
  files as a Git repository with one commit (cases without a project get an empty one).
- **Judges.** Those of `evals/run.py`: what is on the disk (the tests are run again in a sandbox) and what the answer says, never
  what the model says it did. A case passes when most of its runs pass.
  The missing-file check matches statements about the requested file, including negative forms of have, contain and see.
  Reporting a missing port field alone does not establish that the file is missing.
  The log check pairs each service with its own count on the same line, in either order.
  It rejects missing or conflicting pairs, even if the sum is correct.
  A timeout, nonzero exit or adapter error fails the turn even if partial output looks correct.
  Keep the judge revision fixed across clients when comparing runs.
- **Not applicable.** A case that a harness cannot do by its design is `n/a`, not a failure: memory across sessions for a harness
  without memory in its standard settings. A case whose folder is open for reading only runs in the harness's own read-only mode.
- **Settings.** Each harness's standard settings, except what it needs to work against the model server without a person; every
  such deviation is listed below and in `results.json`. Every harness gets its own flag for working without asking, the same
  timeout per turn, a new home (configuration, sessions, memory) for every run of a case, and runs in the same bubblewrap box
  ([`sandbox.py`](sandbox.py)), whose root is an allowlist: `/usr` and the few files of `/etc` that programs need (names,
  certificates, time zone), read-only; the case's folder and the harness's home and cache, writable; its installation,
  read-only. Not the user's home, not this repository, not `/data`, `/opt`, `/var`, `/srv` or `/run`. `--version` runs in the
  same box.
- **One at a time.** One harness, one case, one run at a time. The order of the harnesses turns with every case and run.
- **Warm-up.** Before the cases, each harness answers one short question, not counted: it proves that it starts and reaches
  the model, and fills its cache. A harness that fails here is "not started", and its cases are not counted as failures.

### What is measured

| Measure | How |
|---|---|
| Passed | the judges of `evals/run.py` |
| Time | wall time of the harness's processes for the case, from start to exit, less the time the shared model server was busy with other clients (the proxy waits and asks again when it answers 429 or 503; that wait is recorded as `busy_seconds`) |
| Model calls, tokens in and out | the proxy, from the server's `usage`, the same for every harness. What the harness reports itself is kept apart (`reported_tokens_*`; aider, opencode, Codex and xnloom report them, each in its own way) |
| Generation speed | the proxy, from llama.cpp's `timings` (`predicted_per_second`), median over the calls of a case |
| First token | the proxy: from the start of a streamed request to the first chunk with text, reasoning or a tool call; median over the calls |
| Outside the model | time minus the time in which a request to the model was open: start-up, tools, tests, and the harness's own work |
| Tool calls | as the harness reports them (aider has no tool calls) |

The JSON report keeps milliseconds for the time fields in seconds. Set up all clients in a fresh
`BENCH_TOOLS` folder. The installer precompiles Python dependencies because a read-only installation in
the sandbox cannot save bytecode. Importing a build outside the sandbox mid-run could otherwise change
the startup time of that build.

### The proxy

[`proxy.py`](proxy.py) runs on 127.0.0.1 for the whole run. The harnesses get its address and, as their API key, a random token
of this run; the proxy answers nothing without that token, and only then adds the server's key, which no harness and no
process the benchmark starts ever has (it is taken out of the environment as soon as the proxy has it). It passes on only
POST `/v1/chat/completions`, `/v1/completions` and `/v1/responses`, each a JSON object for the model under test, serialised
again, and GET `/v1/models`; any other path, with dot segments or encoded characters too, is refused. It passes requests on
unchanged, except:

- a streamed chat completion that does not ask for the usage gets `stream_options.include_usage`, so every harness is measured
  alike; it does not change what the model generates;
- requests reach the server one at a time; a request that comes while another is open waits (`queued_ms`, counted as time in the model);
- a 429 or 503 from the server (busy with another client, or overloaded) is asked again every two seconds, for up to ten minutes;
- a streamed answer ends by closing the connection (no keep-alive, no chunked encoding);
- a request for another model than the one under test is refused (and counted), so no harness makes the server load a second model;
- the Responses API (Codex) is translated to Chat Completions ([`responses.py`](responses.py)), because most local servers have
  only the latter. Messages, function tools, free-form tools, reasoning text and usage are translated; hosted tools (web
  search) are left out. Codex's results include this translation.

### Deviations from the standard settings

| Harness | Deviation |
|---|---|
| xnloom | the folder is opened in the mode `auto` (changes and sandboxed commands without asking), the mode xnloom's own evaluations use; the standard is `ask`. A question it still asks is answered no. A read-only folder: the mode `read`. Whether the model is local is decided by xnloom from the address (the proxy is on 127.0.0.1, so it is) |
| aider | `--yes-always`; `--no-check-update` and `--analytics-disable`; a second turn: `--restore-chat-history`; a read-only folder: `--chat-mode ask`. It uses its own standard edit format for an unknown model (`whole`), and commits its changes, as it does by default |
| opencode | `--auto`; its small model (titles) is the model under test; `autoupdate` off, sharing disabled; `--print-logs` (its log on stderr, kept with the run); a second turn: `--session <id>`; a read-only folder: `--agent plan`. Its cache (tools it downloads at its first start) is kept across runs |
| Codex CLI | `approval_policy = "never"`, `sandbox_mode = "workspace-write"` (its own sandbox; `read-only` for a read-only folder); a custom provider with `wire_api = "responses"` through the proxy's translation; a second turn: `codex exec resume <id>`. Its memories feature is off by default and stays off |

## Optional Pi-Bolt comparison

Place the verified Pi-Bolt 1.6.0 Linux distribution (including its sibling files) in
`$BENCH_TOOLS/pi-bolt/` with `pi-start` at the top of that directory. The default setup does not install it.
Use `python -m bench.run --out /tmp/comparison --harness xnloom,pi-bolt,xnloom-b --cases "$CASES" --repeat 3`
with the two builds installed separately and the model variables below. To select the 18 non-domain cases, set

```sh
CASES=$(python -c 'from bench.run import load_evals; print(",".join(c.name for c in load_evals().CASES if c.category != "domain"))')
```

The adapter uses print mode and a fresh OpenAI-compatible provider catalog per case, a 65,536-token
context and an 8,192-token output limit. Offline mode suppresses catalog updates. Only the temporary
proxy token enters the sandbox. Later turns use `--continue`. Read-only cases expose read, grep,
find and ls. Cross-session memory is excluded from shared totals. Print mode gives the final answer
without a reliable tool count. The proxy measures calls and tokens for all participants.

## Run it

```
bench/setup.sh                                   # the harnesses, at fixed versions, in ~/.local/share/xnloom-bench/tools
export BENCH_URL=http://127.0.0.1:8080/v1 BENCH_MODEL=my-model     # any OpenAI-compatible server; BENCH_KEY when it needs one
export BENCH_MODEL_LABEL="Qwen 4 35B-A3B, IQ4_XS, llama.cpp" BENCH_HARDWARE="Apple Silicon Mac"   # how the tables name them

python -m bench.run --out /tmp/bench-smoke --cases conversation,fix-a-bug,read-only-folder   # a quick check of the adapters
BENCH_OUT=~/bench bench/full-run.sh              # everything, three runs each: hours; results in ~/bench/<date>/
python -m bench.table ~/bench/<date>/results.json --readme README.md      # the tables into the README's Benchmarks section
```

Run the Python with the environment `setup.sh` made (`~/.local/share/xnloom-bench/tools/xnloom/bin/python`, which has
`httpx`), from the repository's root. `bench/run.py --help` lists the options: `--harness`, `--cases`, `--repeat`,
`--timeout`, `--keep` (keep the folders of passed runs too) and `--dump` (keep every request and answer of the model).

A run writes `results.json` (after every case, so an interrupted run keeps what it did; every run with its answer, the
harness's own numbers and the proxy's), `table.md`, the output of every turn and the proxy's calls under `logs/`, and the
folders of the cases that failed under `work/`. Expect a few hundred MB for a full run.

Needs Linux with bubblewrap (`bwrap`), Git, and for `setup.sh` uv and npm. The judges run the tests in xnloom's sandbox, also
bubblewrap. No test of the benchmark needs a model: `python -m pytest bench/tests` checks the adapters against output the
harnesses really wrote.

### Select the 18 tasks from the December comparison

After setup, with the server and model configured as above, run from the repository root.
This selects the same tasks. Results depend on the code revision, harness versions and hardware.

```sh
cases=$(python -c 'from bench.run import load_evals
names = [c.name for c in load_evals().CASES if c.category != "domain"]
assert len(names) == 18
print(",".join(names))') || exit 1
BENCH_REPEAT=3 BENCH_TIMEOUT=900 bench/full-run.sh --cases "$cases" --harness xnloom,aider,opencode,codex
```

## Two builds of xnloom

To measure a change, run the build before it and the build with it side by side: they take turns case by case and run by
run, so both meet the same load on the model server (a shared server can slow down for minutes, which a run after another
cannot tell from the change).

```
git checkout main && bench/setup.sh                                   # the build before, as xnloom
git checkout my-change && BENCH_XNLOOM_AS=xnloom-b bench/setup.sh     # the build with the change, as xnloom-b
python -m bench.run --out /tmp/bench-ab --harness xnloom,xnloom-b --repeat 3
```

### Compare older and newer ways of opening a project

Use `xnloom` for a build that needs a separate `workspace open`. Set `BENCH_XNLOOM_AS=xnloom-session`
and `BENCH_XNLOOM_AS=xnloom-session-b` when installing two builds that support `chat --session-mode`.
They open a new project session with the same access in one command. Folderless chat and later turns
work the same way on all three. Choose the same 18 cases as above and install Pi-Bolt separately.

```sh
python -m bench.run --out /tmp/bench-project --cases "$cases" --repeat 3 --timeout 240 \
  --harness xnloom,xnloom-session,pi-bolt,xnloom-session-b
```

## Adding a harness

Write an adapter in [`adapters/`](adapters/) (see `base.py`): the configuration for the model under test, the command of one
turn, and how to read the answer, and what the harness reports, from its output. Add its pinned install to `setup.sh`, its
deviations to the table above, and a test with output it really wrote.

## Limits

- The cases are small, made for a local model: they show whether a harness gets simple work right and what it costs, not how it
  does on a large code base.
- One model. Another model can order the harnesses differently.
- **opencode stalls.** In most of our runs opencode 1.19.6 spends one and a half to three minutes of CPU in its main thread after
  the first answer of a run, before it runs the first tool; later answers go on at once. It happens with and without the proxy
  (opencode talking to the server directly), with and without the box, with a fresh cache and with `--pure`; the cause is not
  known. That time is counted as opencode's (in "Outside the model"), because a user waits for it too, but it may depend on the
  machine. Its pass rate does not depend on it.
- The model server may be shared: time waiting for other clients is taken out (`busy_seconds`), but a busy machine can still
  slow generation; the speed columns show it.
