#!/usr/bin/env bash
# Build the RPMs into dist/. Runs in containers: the host only needs podman.
#   packaging/build-rpm.sh [release number] [fedora|el10]
# fedora: command line, server, terminal interface and the desktop app. el10: the same without the desktop app.
set -euo pipefail
cd "$(dirname "$0")/.."
release=${1:-1} system=${2:-fedora}
case $system in
  fedora) image=localhost/xnloom-desktop-build file=Containerfile.desktop target=target ;;
  el10) image=localhost/xnloom-el10-build file=Containerfile.el10 target=el10-target ;;
  *) echo "usage: $0 [release number] [fedora|el10]" >&2; exit 2 ;;
esac
podman run --rm --security-opt label=disable -v "$PWD":/src -w /src/ui docker.io/library/node:22-slim \
  sh -c 'npm ci --silent --no-audit --no-fund && npm run -s build'
podman build -q -t "$image" -f "packaging/$file" packaging
cache=${XDG_CACHE_HOME:-$HOME/.cache}/xnloom-cargo
mkdir -p "$cache"/{registry,"$target"} dist
podman run --rm --security-opt label=disable -e CARGO_BUILD_JOBS="${CARGO_BUILD_JOBS:-2}" -e CARGO_TERM_COLOR=never -e RELEASE="$release" -e SYSTEM="$system" \
  -v "$PWD":/src:ro -v "$PWD/dist":/dist -v "$cache/registry":/root/.cargo/registry -v "$cache/$target":/target \
  -v "$PWD/desktop/Cargo.lock":/src/desktop/Cargo.lock "$image" bash /src/packaging/in-container.sh
