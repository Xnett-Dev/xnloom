#!/usr/bin/env bash
# The desktop app's tray icon, tested without a screen. After packaging/build-rpm.sh (Fedora) has built the app, this starts it
# under Xvfb with its own D-Bus and checks its StatusNotifierItem: title, icon, the menu, and that "Quit xnloom" ends the app.
set -euo pipefail
if [ "${1:-}" != --inside ]; then
  cd "$(dirname "$0")/.."
  cache=${XDG_CACHE_HOME:-$HOME/.cache}/xnloom-cargo
  exec podman run --rm --security-opt label=disable -v "$PWD/packaging":/p:ro -v "$cache/target":/target:ro \
    localhost/xnloom-desktop-build bash /p/test-tray.sh --inside
fi

fail() { echo "FAIL: $*"; echo "--- the app said"; grep -v "WebKitGTK\|MESA" /tmp/app.log | tail -10; exit 1; }
Xvfb :9 -screen 0 1280x800x24 >/dev/null 2>&1 &
sleep 1
export DISPLAY=:9 HOME=/tmp/h XDG_RUNTIME_DIR=/tmp/rt
mkdir -p /tmp/h /tmp/rt && chmod 700 /tmp/rt
DBUS_SESSION_BUS_ADDRESS=$(dbus-daemon --session --fork --print-address)
export DBUS_SESSION_BUS_ADDRESS
/target/release/xnloom-desktop >/tmp/app.log 2>&1 &
app=$!
name=
for _ in $(seq 1 30); do
  name=$(gdbus call --session --dest org.freedesktop.DBus --object-path /org/freedesktop/DBus --method org.freedesktop.DBus.ListNames \
    | grep -o "org.kde.StatusNotifierItem-[0-9-]*" | head -1 || true)
  [ -n "$name" ] && break
  sleep 1
done
[ -n "$name" ] || fail "no tray item on the bus"
get() { gdbus call --session --dest "$name" --object-path /StatusNotifierItem --method org.freedesktop.DBus.Properties.Get org.kde.StatusNotifierItem "$1"; }
[ "$(get Title)" = "(<'xnloom'>,)" ] || fail "title is $(get Title)"
get IconPixmap | grep -q "(64, 64, \[byte" || fail "no 64 px icon"
menu=$(get Menu | grep -o "'/[^']*'" | tr -d "'")
layout=$(gdbus call --session --dest "$name" --object-path "$menu" --method com.canonical.dbusmenu.GetLayout 0 'int32 -1' '[]')
for label in "Open xnloom" "Quit xnloom"; do
  echo "$layout" | grep -q "'label': <'$label'>" || fail "no menu item $label"
done
quit=$(echo "$layout" | grep -o "([0-9]*, {[^}]*'label': <'Quit xnloom'>" | grep -o "^([0-9]*" | tr -d '(')
gdbus call --session --dest "$name" --object-path "$menu" --method com.canonical.dbusmenu.Event "$quit" clicked '<"">' 0 >/dev/null
for _ in $(seq 1 10); do kill -0 "$app" 2>/dev/null || break; sleep 1; done
kill -0 "$app" 2>/dev/null && fail "the app still runs after Quit xnloom"
echo "tray: $name, title xnloom, 64 px icon, Open xnloom and Quit xnloom; Quit ended the app"
