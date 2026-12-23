#!/bin/bash
# The interface's tests in WebKit, the engine of the desktop window on Linux, in Playwright's own image: a host seldom has all of
# WebKit's libraries. The test server runs here, in a folder of its own that the container is given and the tests are told of;
# the browser reaches the server on the host's network.
#   ui/webkit.sh [options for playwright test]      needs podman and `npm ci`
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p test-results
version=$(node -p "require('./node_modules/@playwright/test/package.json').version")
home=$(mktemp -d "${TMPDIR:-/tmp}/xnloom-ui-XXXXXXXX")
PYTHONPATH=../src:../tests "${XNLOOM_PYTHON:-../.venv/bin/python}" ../tests/ui_server.py 8917 "$home" >test-results/webkit-server.log 2>&1 &
server=$!
trap 'kill -TERM $server 2>/dev/null; wait $server 2>/dev/null || true; rm -rf "$home"' EXIT
ready=
for _ in $(seq 60); do
  if [ -s "$home/project-path" ] && curl -fso /dev/null http://127.0.0.1:8917/; then ready=1; break; fi
  kill -0 $server 2>/dev/null || break
  sleep 0.5
done
[ -n "$ready" ] || { echo "the test server did not start; see ui/test-results/webkit-server.log" >&2; exit 1; }
# label=disable: SELinux would otherwise refuse the container its view of the checkout, short of relabelling the checkout itself.
# The files of the checkout outside ui/ that tests read (Loomi's states and cases) are where ../ finds them.
podman run --rm --network=host --userns=keep-id --security-opt label=disable -e XNLOOM_UI_HOME="$home" \
  -v "$PWD":/ui:ro -v "$PWD/test-results":/ui/test-results -v "$home":"$home" -w /ui \
  -v "$PWD/../src/xnloom/loomi.json":/src/xnloom/loomi.json:ro -v "$PWD/../tests/loomi_cases.json":/tests/loomi_cases.json:ro \
  "mcr.microsoft.com/playwright:v$version-noble" npx playwright test --config playwright.webkit.config.ts --trace off "$@"
