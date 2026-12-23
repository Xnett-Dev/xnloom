<p align="center">
  <img src="brand/xnloom-banner.svg" alt="xnloom. Your models. Your memory. Your intelligence. The open-source, local-first AI harness. By Xnett." width="760">
</p>

# xnloom

**Your models. Your memory. Your intelligence.**

xnloom, by Xnett, is an AI assistant that runs on your own computer. It chats, reads and changes the files of a project, runs
commands in a sandbox, remembers what you ask it to, and works with the models you choose: on your own machine, or from a
provider. The same local server is behind all three ways to use it:

- **`xnloom`** in a terminal: the full-screen interface, or one question with `xnloom chat "..."`
- **xnloom desktop**, the window, for Linux
- **scripts**: `xnloom chat --json` prints every event as a line of JSON

**[Download 0.1.0a6 for Linux](https://github.com/Xnett-Dev/xnloom/releases/tag/v0.1.0a6)** · [Install and verify](docs/installation.md#install) · [Benchmarks](#benchmarks) · [Apache-2.0](LICENSE)

## What it does

- **Any model.** Ollama, llama.cpp, LM Studio, MLX, vLLM and every other server with the OpenAI API; OpenAI, a ChatGPT plan,
  Anthropic, Google Gemini, Mistral and OpenRouter. Use one, or let xnloom choose per request and say why.
- **Local first.** A switch keeps everything on your own machines. An assistant can have that rule for itself.
- **You decide.** Reading is free; changes and commands are asked about, with the change shown first. You choose how much to allow.
- **Memory and skills.** Facts you can see, change and delete, kept apart per project. Skills in the open Agent Skills format,
  from the [bundled library](src/xnloom/skills/builtin) or your own.
- **Model profiles.** The [bundled profiles](src/xnloom/routing/profiles) describe context windows and sampling settings for different model families.
- **MCP.** Tools from any MCP server, behind the same questions.
- **Pictures.** Make and change pictures with any image model that speaks the OpenAI images API; they are saved in your
  project and shown in the chat. Off until you choose a model.
- **Web search, your choice.** Your own SearXNG, or Brave Search, Tavily, Exa or Ollama web search with your key. Off until you choose.
- **Honest results.** An answer that says a file was changed when none was is sent back once, and corrected if it stands.
- **Made for small models.** An outline of the project, search of the code by meaning, the project's own checkers, and its
  tests run before an answer that changed files, with one chance to fix what broke.

xnloom sends no statistics and contacts nothing but the models, servers, search service and pages you use it with.

## On your phone

Your phone uses the harness on your computer, in its browser or as an app on the home screen, paired once with a code. Two
ways in; the [guide](docs/guide.md#on-your-phone) has the details.

**Tailscale, the easy way.** No proxy, DNS or firewall, and never on the public internet.

1. Tailscale on the computer and the phone, signed in to the same tailnet.
2. In the Tailscale admin console, under DNS: MagicDNS and HTTPS Certificates on. On Linux, once: `sudo tailscale set --operator=$USER`.
3. Settings > Devices > Use Tailscale, or `xnloom device tailscale on`. The phone opens `https://<computer>.<tailnet>.ts.net/`.
4. Settings > Devices > Add a device > Make a code, and scan it with the phone.

**Your own proxy and VPN**, for example Nginx Proxy Manager and WireGuard (step by step in
[installation](docs/installation.md#nginx-proxy-manager-and-wireguard-step-by-step)):

1. A name for xnloom that points at the proxy, in your local DNS (`xnloom.home.example`).
2. In xnloom's `network:` settings: `host` (the computer's address, `192.0.2.10`), `port` (`8790`), `public_url`
   (`https://xnloom.home.example/`) and `trusted_proxies` (the proxy, `198.51.100.5/32`). The firewall opens that port to the
   proxy only.
3. A proxy host to `http://192.0.2.10:8790` with a Let's Encrypt certificate (a DNS challenge works for a name only on your
   network), Force SSL, and `X-Forwarded-For` set from the real connection.
4. The proxy host allows your network and the VPN only. The phone reaches it through WireGuard, then pairs with a code.

## Start

**[0.1.0a6](https://github.com/Xnett-Dev/xnloom/releases/tag/v0.1.0a6) is an alpha release.** Start with a local model and a project you can restore.
Connected operation depends on the remote server's capabilities. Paired devices need a server that
enforces device file policy to open files over a connection.

The 0.1.0a6 Linux packages target Fedora 45, Debian 13 and Ubuntu 24.04 and 26.04 (command line, terminal and desktop) and AlmaLinux 10
(command line and terminal), x86-64.

Follow the [installation guide](docs/installation.md#install) for your distribution. With a local model server running,
set up xnloom, check that it can reach the model and open a project.

```sh
xnloom setup
xnloom doctor
cd my-project && xnloom
```

For a single read-only question about a folder, use `xnloom chat --folder my-project --session-mode read -- "Where are the tests?"`.
This leaves the project's saved permission mode unchanged. A model can answer without verifying a change.
Open **How this was answered** to check the Core version and any test results.

## Benchmarks

### 0.1.0a6 and Pi-Bolt with one local model

**23 December 2026** · xnloom `787bf22433b2` · Pi-Bolt 1.6.0 · Qwen4 35B-A3B UD-IQ4_XS

On 17 shared tasks, **xnloom passed 194 of 204 attempts and Pi-Bolt passed 190** under stricter checks
applied after the run. Pi-Bolt had the lower median time, 3.71 seconds against 3.89.
One rename accounted for the difference in pass counts. A timeout also affected the totals.

![Strict checks and median time for each of the 17 tasks](docs/benchmarks/alpha-comparison.svg)

<details>
<summary>How a single timeout affected the totals</summary>

![Time and input tokens with and without the timeout](docs/benchmarks/alpha-timing.svg)

</details>

[Full results, original scores and test conditions](docs/benchmarks/benchmark.md)

### Earlier development measurements

The next two comparisons cover development commit `624050a2f122` on 22 December 2026.
Their versions, task sets and scoring rules differ from the alpha comparison above.

#### Four harnesses on 18 tasks

<!-- bench:start -->
**22 December 2026** · Qwen 4 35B-A3B IQ4_XS · Apple Silicon Mac

We ran the xnloom development candidate, Codex CLI, OpenCode and Aider three times per applicable task.
The chart covers the **17 tasks all four could attempt**. Only xnloom supports the extra cross-session memory
task in this configuration. It passed all three memory trials, for **54 of 54 trials overall**.

![Tasks passed, elapsed seconds, model calls and input tokens on 17 shared tasks](docs/images/four-harnesses.svg)

| Harness | Tasks passed | Trials passed | Elapsed | Model calls | Input tokens |
|---|---:|---:|---:|---:|---:|
| xnloom | 17/17 | 51/51 | 122.4 s | 67 | 310,019 |
| Codex CLI | 17/17 | 50/51 | 178.4 s | 74 | 505,610 |
| OpenCode | 16/17 | 47/51 | 1,329.6 s | 87 | 643,480 |
| Aider | 10/17 | 29/51 | 174.8 s | 33 | 46,354 |

Two successful trials out of three pass a task. The time, call and token columns sum the median for each task,
including failures. The suite was written for xnloom. Short runs can also mean that a harness stopped early.

[Detailed results and timing](docs/harness-comparison.md) · [How to run the suite](bench/README.md)

<details>
<summary>See the pass counts for all 18 tasks</summary>

![Number of successful trials per task and harness](docs/images/trial-results.svg)

</details>

<!-- bench:end -->

#### Editing Python and TypeScript together

The development candidate cut median task time from **26.75 to 13.40 seconds** and used **58% fewer tool calls**
than build 31. Both versions passed all **6 independent checks**. Each tackled two tasks three times with the same local model.

![Build 31 and candidate on six paired trials. Median time fell 50%, tool calls fell 58% and input tokens fell 66%.](docs/images/cross-language.svg)

One build 31 run took 179.2 seconds after repeated edits. The candidate also had the lower median on each task,
though it lost one of the six paired runs. These results cover an unreleased candidate and a small sample.

[See all 12 runs, token counts and test method](docs/cross-language.md)

## More

- [Installation](docs/installation.md): packages, first start, upgrade, rollback and removal
- [Guide](docs/guide.md): providers, permissions, memory, skills, MCP, settings and where things are kept
- [Extending](docs/extending.md): skills, model profiles, MCP servers, providers, built-in tools and how memory works
- [Harness Protocol](docs/protocol.md): what a client and a harness say to each other
- [Architecture](docs/architecture.md): the parts and how a request goes through them
- [Development](docs/development.md): source, tests and packages; [Contributing](CONTRIBUTING.md)
- [Releasing](docs/releasing.md): evaluations against real models, release candidates, versions, channels, branches and CI
- [Security](SECURITY.md) · [Changes](CHANGELOG.md) · [Licence](LICENSE): Apache-2.0 ([why](docs/licence.md))

## Name and logo

The name is written in lower case: xnloom, also at the start of a sentence, and its parts the same way (xnloom desktop,
xnloom core, xnloom CLI). The logo files, colours and fonts are in [brand/](brand/README.md).
