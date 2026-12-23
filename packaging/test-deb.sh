#!/usr/bin/env bash
# The .deb packages from packaging/build-deb.sh, installed and used in a throwaway container of the plain release.
#   packaging/test-deb.sh [target...]        debian13, ubuntu24.04, ubuntu26.04 or all (the default); packages from dist/
# For each target: apt installs both packages (so their dependencies resolve from the release's own archive), and then, as an
# ordinary user, xnloom --version, the server started in the background answers /harness/v1/info, xnloom tui runs in a
# terminal until it is stopped, the desktop app finds every library (ldd), shows its tray icon under Xvfb and keeps running, and
# apt purge leaves no file behind.
# Exit status: 0 all passed, 1 a test failed, 2 wrong arguments or no packages.
set -euo pipefail
if [ "${1:-}" = --inside ]; then
  export DEBIAN_FRONTEND=noninteractive
  step() { echo "-- $*"; }
  fail() { echo "FAIL: $*" >&2; exit 1; }
  step "apt install"
  apt-get update -qq
  apt-get install -y -qq --no-install-recommends /debs/xnloom_*.deb /debs/xnloom-desktop_*.deb curl xvfb xauth dbus libglib2.0-bin >/tmp/apt.log 2>&1 \
    || { tail -20 /tmp/apt.log; fail "apt could not install the packages"; }
  dpkg -s xnloom xnloom-desktop | sed -n 's/^\(Package\|Version\|Depends\): /  /p'
  useradd -m tester
  as() { runuser -u tester -- env HOME=/home/tester XDG_RUNTIME_DIR=/tmp/rt "$@"; }
  install -d -o tester -m700 /tmp/rt
  step "xnloom --version"
  as xnloom --version || fail "xnloom --version"
  step "server in the background, /harness/v1/info"
  started=$(as xnloom serve --background | cat) || fail "xnloom serve --background"
  read -r url token < <(python3 -c 'import json, sys; r = json.loads(sys.argv[1]); print(r["url"], r["token"])' "$started")
  info=$(curl -fsS -H "Authorization: Bearer $token" "$url/harness/v1/info") || fail "the server does not answer $url/harness/v1/info"
  python3 -c 'import json, sys; r = json.loads(sys.argv[1]); print("  protocol", r["protocol"], "version", r["version"])' "$info"
  step "xnloom tui in a terminal for five seconds"
  as xnloom tui --help >/dev/null || fail "xnloom tui --help"
  # script gives it a terminal of its own; timeout stays outside, so that the interface keeps the terminal in the foreground.
  code=0; as env TERM=xterm-256color timeout 5 script -qec "stty rows 40 cols 120; xnloom tui" /dev/null >/tmp/tui.log 2>&1 || code=$?
  [ "$code" = 124 ] || { tail -c 600 /tmp/tui.log; fail "the terminal interface ended by itself (exit $code)"; }
  grep -q "Local Harness" /tmp/tui.log || fail "the terminal interface drew nothing"
  echo "  ran until stopped, $(wc -c < /tmp/tui.log) bytes drawn"
  as xnloom stop
  step "ldd xnloom-desktop"
  ! ldd /usr/bin/xnloom-desktop | grep "not found" || fail "the desktop app misses libraries"
  echo "  $(ldd /usr/bin/xnloom-desktop | wc -l) libraries found"
  step "xnloom-desktop under Xvfb"
  Xvfb :9 -screen 0 1280x800x24 >/dev/null 2>&1 &
  sleep 1
  bus=$(as dbus-daemon --session --fork --print-address)
  as env DISPLAY=:9 DBUS_SESSION_BUS_ADDRESS="$bus" xnloom-desktop >/tmp/desktop.log 2>&1 &
  app=$!
  tray=
  for _ in $(seq 1 30); do     # its tray icon (StatusNotifierItem) on the session bus
    tray=$(as env DBUS_SESSION_BUS_ADDRESS="$bus" gdbus call --session --dest org.freedesktop.DBus --object-path /org/freedesktop/DBus \
      --method org.freedesktop.DBus.ListNames | grep -o "org.kde.StatusNotifierItem-[0-9-]*" | head -1 || true)
    [ -n "$tray" ] && break
    sleep 1
  done
  [ -n "$tray" ] || { tail -20 /tmp/desktop.log; fail "no tray icon on the bus"; }
  sleep 5
  kill -0 "$app" 2>/dev/null || { tail -20 /tmp/desktop.log; fail "the desktop app ended by itself"; }
  ! grep -i "panicked" /tmp/desktop.log || fail "the desktop app panicked"
  kill "$app" 2>/dev/null || true; as xnloom stop >/dev/null || true
  sleep 1
  echo "  tray icon $tray; still running five seconds later"
  step "apt purge"
  apt-get purge -y -qq xnloom-desktop xnloom >/dev/null 2>&1 || fail "apt purge"
  left=$(ls -d /usr/lib/xnloom /usr/bin/xnloom* /usr/share/doc/xnloom* /usr/share/applications/xnloom.desktop \
    /usr/share/icons/hicolor/*/apps/xnloom.* 2>/dev/null || true)
  [ -z "$left" ] || fail "left behind: $left"
  echo "  nothing left"
  exit 0
fi

cd "$(dirname "$0")/.."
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
failed=()
for target in "${targets[@]}"; do
  image=$(image_of "$target") || { echo "unknown target $target" >&2; exit 2; }
  debs=$(mktemp -d)
  cp dist/*_*"~$target"_*.deb "$debs/" 2>/dev/null || { echo "no packages for $target in dist/; run packaging/build-deb.sh" >&2; rm -rf "$debs"; exit 2; }
  echo "== $target"
  podman run --rm --security-opt label=disable -v "$PWD/packaging/test-deb.sh":/test-deb.sh:ro -v "$debs":/debs:ro "$image" \
    bash /test-deb.sh --inside || failed+=("$target")
  rm -rf "$debs"
done
[ ${#failed[@]} -eq 0 ] || { echo "failed: ${failed[*]}" >&2; exit 1; }
echo "passed: ${targets[*]}"
