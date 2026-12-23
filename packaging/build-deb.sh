#!/usr/bin/env bash
# Build the .deb packages into dist/. Runs in containers: the host only needs podman.
#   packaging/build-deb.sh [release number] [target...]
#
#   release number  the package revision, default 1 (as for build-rpm.sh)
#   target          debian13, ubuntu24.04, ubuntu26.04 or all (the default); several may be given
#
# Each target gets two packages, built in a container of that release, for amd64:
#   dist/xnloom_<version>-<release>~<target>_amd64.deb           command line, server and terminal interface
#   dist/xnloom-desktop_<version>-<release>~<target>_amd64.deb   the desktop app (needs xnloom of the same version)
# <version> is the source's __version__ written as for RPM: 0.1.0a2.dev0 is 0.1.0~a2~dev0, so it sorts before 0.1.0. A build
# replaces the packages of its target in dist/. The last lines of the output are "dist/<file> <size>", one per package.
#
# Environment: CARGO_BUILD_JOBS (default 2); XDG_CACHE_HOME holds the Cargo cache (xnloom-cargo/, shared with build-rpm.sh).
# Test the packages with packaging/test-deb.sh, scan them with packaging/scan.sh.
# Exit status: 0 built, 1 a build failed (the output says where), 2 wrong arguments.
set -euo pipefail
cd "$(dirname "$0")/.."
release=${1:-1}
shift || true
[[ $release =~ ^[0-9]+$ ]] || { echo "usage: $0 [release number] [debian13|ubuntu24.04|ubuntu26.04|all]..." >&2; exit 2; }
image_of() {
  case $1 in
    debian13) echo docker.io/library/debian:13 ;;
    ubuntu24.04) echo docker.io/library/ubuntu:24.04 ;;
    ubuntu26.04) echo docker.io/library/ubuntu:26.04 ;;
    *) return 1 ;;
  esac
}
targets=("$@")
[ ${#targets[@]} -gt 0 ] && [ "${targets[*]}" != all ] || targets=(debian13 ubuntu24.04 ubuntu26.04)
for target in "${targets[@]}"; do
  image_of "$target" >/dev/null || { echo "unknown target $target; use debian13, ubuntu24.04, ubuntu26.04 or all" >&2; exit 2; }
done

podman run --rm --security-opt label=disable -v "$PWD":/src -w /src/ui docker.io/library/node:22-slim \
  sh -c 'npm ci --silent --no-audit --no-fund && npm run -s build' || exit 1
cache=${XDG_CACHE_HOME:-$HOME/.cache}/xnloom-cargo
mkdir -p "$cache/registry" dist
for target in "${targets[@]}"; do
  echo "== $target"
  image=localhost/xnloom-deb-build-$target
  podman build -q -t "$image" --build-arg BASE="$(image_of "$target")" -f packaging/Containerfile.deb packaging >/dev/null || exit 1
  mkdir -p "$cache/deb-$target"
  podman run --rm --security-opt label=disable -e CARGO_BUILD_JOBS="${CARGO_BUILD_JOBS:-2}" -e CARGO_TERM_COLOR=never \
    -e RELEASE="$release" -e TARGET="$target" \
    -v "$PWD":/src:ro -v "$PWD/dist":/dist -v "$cache/registry":/root/.cargo/registry -v "$cache/deb-$target":/target \
    -v "$PWD/desktop/Cargo.lock":/src/desktop/Cargo.lock "$image" bash /src/packaging/in-container-deb.sh || exit 1
done
