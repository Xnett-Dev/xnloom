# Development

| Folder | Holds |
|---|---|
| `src/xnloom` | the harness, its server and the command line (Python 3.12 or newer) |
| `ui` | the interface of the desktop app and the browser (React) |
| `tui` | the terminal interface (Rust, ratatui) |
| `desktop` | the window around `ui` (Rust, Tauri) |
| `packaging` | builds, tests and scans, all in containers |

```
python3 -m venv .venv && .venv/bin/pip install -e ".[server,mcp,keyring,dev]"
.venv/bin/ruff check src tests && .venv/bin/python -m pytest -q
(cd ui && npm ci && npm run build && npx playwright test)
ui/webkit.sh                          # the same tests in WebKit, the engine of the desktop window; needs podman
tui/cargo.sh test                     # also clippy and fmt; needs only podman

packaging/test.sh                     # everything that needs no display, in a clean container
packaging/build-rpm.sh 1 fedora       # or el10; the packages end up in dist/
packaging/build-deb.sh 1              # .deb for Debian 13, Ubuntu 24.04 and 26.04 (or name one), into dist/
packaging/test-deb.sh                 # installs them with apt in clean containers and uses them, also the desktop app
packaging/test-tray.sh                # after the Fedora build: the desktop app's tray icon, without a screen
packaging/scan.sh                     # list of contents of the .rpm and .deb, and known vulnerabilities
```

The tests use stand-ins for the model servers that speak the real protocols. No test needs a key or a model.

Every client uses only the [Harness Protocol](protocol.md). A change to it keeps older clients working within version 1.

## The harness inside another program

`xnloom.harness.loop` is the agent loop without any storage, users or screens; xnloom's own server is one user of it. A
platform subclasses `Host` (every method says what it is for and has a safe default), describes the run in a `RunSpec` and
calls `run`. Its own tool names go in `RunSpec.roles`, so the checks of an answer know what changed a file and what is a
source. The wheel needs only `httpx` and `pyyaml`; the rest of the dependencies belong to the server and the clients.

## Runtime checks

Local chat builds a short parser from the same definitions as the complete command line. When Core is absent,
the client starts the server before importing its HTTP transport. The background server uses the installed
module with Python safe path enabled. Frozen builds retain the existing serve command. The client prepares
its YAML parser during startup and reads settings after connecting. The server uses the same settings
snapshot for network validation and Core, with command-line overrides confined to the listener.
Core starts the MCP worker thread and event loop when it first needs an enabled MCP server.

Code search checks each file name once per batch of ripgrep matches. It uses the sorted line numbers to
locate each scoring window. Before returning a snippet it rechecks the current path, file type and size.
No path decisions are shared across searches.

History compaction measures the request once. For each shortened tool result it subtracts the difference
in JSON-encoded UTF-8 bytes and checks the target at the end of the round. The latest round stays intact.

Skill headers and model profiles use PyYAML's native safe loader when installed and the Python safe loader
otherwise. The runtime tests compare the results for every bundled skill and profile.

Run `python -m pytest -q -s tests/test_runtime_speed.py` on Linux. A test starts a fresh Core, sends two CLI
questions to a simulated model and confirms that the second question reused the same process. It records elapsed
milliseconds, CPU milliseconds for CLI and Core, and the final Core RSS in KiB. The normal Python test suite includes it.

On a stable runner, set limits with `XNLOOM_MAX_COLD_MS`, `XNLOOM_MAX_WARM_MS`, `XNLOOM_MAX_COLD_CPU_MS`,
`XNLOOM_MAX_WARM_CPU_MS` and `XNLOOM_MAX_CORE_RSS_KIB`. Each limit is optional. Calibrate them on that runner first.
The test also checks that settings stay lightweight, that skill selection derives word forms once per distinct prompt
word and that the local HTTP shortcut leaves proxy, redirect and HTTPS settings alone.

## Prompt and read budgets

The standalone server lists built-in skills by name. Selection still uses full descriptions, and the prompt keeps
selected instructions and descriptions for imported skills. A successful file edit returns a short receipt to the
model. Clients still get the patch in the event stream. Chat follow-ups outside a project distinguish visible
messages from stored memory. Earlier user text stays in its original role. Read-only folders use lookup guidance
in place of editing and testing advice. After a repeated save of the same path, the next command with exit
code zero prompts the model to check for remaining issues. This does not confer verification status.

Parallel calls share successful results only for identical reads marked cacheable by the host. A failed read can
be retried. A change clears previous results. The terminal reuses its initial settings and requests the local
memory and workspace lists after relevant tool calls or when the user opens a list. Remote sessions keep refreshing
both lists after each task.

## Checks before answering

Python test discovery probes for pytest only when a project requests it or no test file is in a package.
An unavailable pytest falls back to the existing unittest discovery rules.

The first new source file in a task gets a short request for assertions covering representative inputs and
boundaries when checks and commands are enabled. This suggestion does not count as a passing test.

For explicit English and Norwegian requests to save a fact, the server checks whether the memory tool ran.
It asks the model again at most once if it skipped an available tool. A failed or refused call is not retried.
If no save succeeded, a notice accompanies the answer. This checks execution, not the accuracy of the stored fact.
Turning off memory for a session disables both automatic recall and the built-in memory tools.

For bug fixes in a writable project, the server suggests a narrow correction before the first edit. When
commands and project checks are available, the suggestion includes boundary inputs. It is also supplied when
a folder is opened mid-task. Only actual test outcomes count toward verification.
