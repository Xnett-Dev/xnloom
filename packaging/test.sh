#!/usr/bin/env bash
# Every test that needs no display, in the container the packages are built in. Nothing is written to the source.
set -euo pipefail
cd "$(dirname "$0")/.."
image=localhost/xnloom-desktop-build cache=${XDG_CACHE_HOME:-$HOME/.cache}/xnloom-cargo
podman build -q -t "$image" -f packaging/Containerfile.desktop packaging >/dev/null
mkdir -p "$cache"/{registry,test-target}
podman run --rm --security-opt label=disable -e CARGO_BUILD_JOBS="${CARGO_BUILD_JOBS:-2}" -e CARGO_TERM_COLOR=never \
  -v "$PWD":/src:ro -v "$cache/registry":/root/.cargo/registry -v "$cache/test-target":/target "$image" bash -c '
  set -euo pipefail
  mkdir /tmp/work && tar -C /src --exclude=./dist --exclude=node_modules --exclude=./.venv --exclude=./tui/target -c . | tar -C /tmp/work -x
  cd /tmp/work
  python3 -m venv /tmp/venv && /tmp/venv/bin/pip install --quiet ".[server,mcp,keyring,dev]"
  /tmp/venv/bin/ruff check src tests
  (cd tui && cargo fmt --check && cargo clippy -q --locked --all-targets --target-dir /target -- -D warnings && cargo test -q --locked --target-dir /target)
  /tmp/venv/bin/python -m pytest -q -p no:cacheprovider'
