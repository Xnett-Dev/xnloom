# Why xnloom uses Apache-2.0

**Chosen: Apache-2.0** (2026-12-20). `LICENSE` holds the text and `NOTICE` the attribution; the packages say `Apache-2.0`.
This page is the assessment the choice was based on.

## What xnloom contains

**Its own code.** The harness, server, command line, terminal interface, desktop app and interface are written for xnloom.
Parts of the harness began in Ops Center, a private system by the same author, and were rewritten here; no source files of
others are copied into the repository (a search for copyright headers and "adapted from" in `src`, `ui/src`, `tui/src`,
`desktop/src`, `evals` and `packaging` finds none). The public history starts in this repository, so no private history comes
along.

**What it ships with.** Licences of the parts in the packages, read from the packages themselves:

| Licence | Parts |
|---|---|
| MIT | pydantic, anyio, attrs, h11, jsonschema, keyring, mcp, PyJWT, truststore and more (Python); React, react-markdown, remark-gfm, CodeMirror, xterm.js, qrcode-generator (interface); ratatui, crossterm, tokio, serde, reqwest (Rust, most also Apache-2.0) |
| BSD-3-Clause | httpx, httpcore, Starlette, uvicorn, click, idna, sse-starlette (Python); highlight.js |
| Apache-2.0 | python-multipart, opentelemetry-api; Tauri (also MIT) |
| ISC | lucide-react (icons) |
| PSF-2.0 | typing_extensions |
| MPL-2.0 | certifi (the list of certificate authorities, shipped unchanged) |
| OFL-1.1 | Inter and JetBrains Mono (the fonts) |
| LGPL-2.1+, from the system | WebKitGTK, which the desktop app uses through the system's library and does not ship |

`packaging/notices.py` gathers the licence texts of the compiled parts into the packages and checks every part, the Python
packages too: a build stops when a part has no licence, or when every licence it offers would bind xnloom (GPL, AGPL, SSPL,
BUSL, non-commercial or proprietary terms; the LGPL does not). `packaging/scan.sh` lists every part with its version
(CycloneDX).

## Compatibility

Every licence above allows use, change and redistribution in a project under a permissive licence, also commercially, as long
as their notices are kept. MPL-2.0 asks for changes to certifi's own files to be published; it is shipped unchanged. OFL-1.1
lets the fonts be bundled but not sold on its own. LGPL applies to WebKitGTK, which is linked from the system, not copied.
Nothing is under GPL or AGPL, so no part forces a copyleft licence on xnloom.

## Choosing Apache-2.0

| | Apache-2.0 | MIT | GPL-3.0 / AGPL-3.0 |
|---|---|---|---|
| Others may build on it, also in closed products | yes | yes | only under the same licence |
| Explicit patent grant from contributors | yes | no | yes |
| Contributions are under the same terms without a separate agreement | yes (section 5) | implied | yes |
| Fits the licences of what it ships with | yes | yes | yes |
| Same as Tauri, Kubernetes and most AI tooling | yes | partly | no |

We chose Apache-2.0 because its permissive terms let others embed the harness in their tools and platforms.
It also includes a patent grant and a clear rule for contributions. A copyleft
licence would keep improvements open, but would also keep xnloom out of many of the places it is meant for.

To apply it: add `LICENSE` (the Apache-2.0 text) and a `NOTICE` with "xnloom, by Xnett"; set `xn_license` in
`packaging/xnloom.spec`, `license` in `pyproject.toml`, `ui/package.json`, `tui/Cargo.toml` and `desktop/Cargo.toml`; and say so
in the README. `CONTRIBUTING.md` then needs no separate contributor agreement.

## Licence texts supplied separately

Some workspace members ship without a copy of their workspace licence. The build uses the
reviewed copies in `packaging/licences` only for the ecosystem, package, version and licence
declaration listed in `packaging/notices.py`. A new release without a text needs another review.
The package's own text takes precedence. The combined notices are in `THIRD-PARTY.txt`.

| File | Source |
|---|---|
| alloc.txt | [Dropbox workspace](https://github.com/dropbox/rust-alloc-no-stdlib/blob/0a81fd6928ea3b33c8cd484aa4575d50ffb98012/LICENSE) |
| dl.txt | [dlopen2 and its derive crate](https://github.com/OpenByteDev/dlopen2/blob/cc80e4a0a90d499b677fdf7743699b4b3a43a989/LICENSE), with contact addresses omitted |
| indicator.txt | LICENSE-MIT in libappindicator 0.10.0, the parent of sys at d9cfa26a20f9f1f91869d0253acd7d5adeda9999 |
| mpl.txt | Mozilla Public License 2.0, copied from termina 0.3.3 LICENSE-MPL. The unmodified [selectors source](https://crates.io/crates/selectors/0.41.0) declares MPL-2.0. |
| qr.txt | [QR Code Generator](https://github.com/kazuhikoarase/qrcode-generator/blob/master/LICENSE), blob 150770c0fc2994865ccdbef6662735cc083e780d, attribution checked against the module header |
| rat.txt | [Ratatui workspace](https://github.com/ratatui/ratatui/blob/e665c36cb14752a61cd777fbd06dbef8474f2add/LICENSE) |
| tau.txt | [Tauri workspace](https://github.com/tauri-apps/tauri/blob/e8a798648533627cda58889c09ec970a47e56dc8/LICENSE-MIT) |
| vt.txt | MIT text for [vtparse](https://github.com/wezterm/wezterm/blob/edeae72b5fc55c7fa4aa1d08bbefd08c5493f757/LICENSE.md) and [wezterm-input-types](https://github.com/wezterm/wezterm/blob/d5ca5509b95edc31291ba29bd1fcbf3f0b12c92d/LICENSE.md). The separate font note concerns fonts outside these crates. |
