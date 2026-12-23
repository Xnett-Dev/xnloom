#!/usr/bin/env bash
# The part of build-rpm.sh that runs inside the build container.
set -euo pipefail
version=$(sed -n 's/^__version__ = "\(.*\)"/\1/p' /src/src/xnloom/__init__.py)
# Python's 0.2.0.dev0, 0.2.0rc1 and 0.2.0a2.dev0 are 0.2.0~dev0, 0.2.0~rc1 and 0.2.0~a2~dev0 in RPM, which sort before 0.2.0.
rpm_version=$(printf '%s' "$version" | sed -E 's/\.?(a|b|rc)([0-9]+)/~\1\2/; s/\.?dev([0-9]+)$/~dev\1/')
license=$(sed -n 's/^license = "\(.*\)"/\1/p' /src/pyproject.toml)
stage=/tmp/stage lib=$(rpm --eval %_libdir)/xnloom

python3 -m venv --without-pip "$lib"
mkdir /tmp/build && tar -C /src --exclude=./dist --exclude=node_modules --exclude=./.venv --exclude=./.git --exclude=./tui/target -c . | tar -C /tmp/build -x
python3 -m pip --python "$lib/bin/python" install --quiet --root-user-action=ignore "/tmp/build[server,mcp,keyring]"
# In the copy: the build of Tauri writes schema files beside its source.
[ "$SYSTEM" = el10 ] || (cd /tmp/build/desktop && cargo build --release --locked --target-dir /target)
(cd /tmp/build/tui && cargo build --release --locked --target-dir /target)

mkdir -p "$stage/usr/bin" "$stage$lib"
cp -a "$lib/." "$stage$lib/"
ln -s "${lib/#\/usr/..}/bin/xnloom" "$stage/usr/bin/xnloom"
install -m755 /target/release/xnloom-tui "$stage/usr/bin/"
options=() compiled=(tui)
if [ "$SYSTEM" = el10 ]; then
  options=(--without desktop)
else
  compiled+=(desktop)
  install -m755 /target/release/xnloom-desktop "$stage/usr/bin/"
  desktop-file-install --dir "$stage/usr/share/applications" /src/packaging/xnloom.desktop
  install -Dm644 /src/ui/public/logo.svg "$stage/usr/share/icons/hicolor/scalable/apps/xnloom.svg"
  for size in 32 64 128 256 512; do
    install -d "$stage/usr/share/icons/hicolor/${size}x${size}/apps"
    magick -background none /src/desktop/icons/icon.png -resize "${size}x${size}" "$stage/usr/share/icons/hicolor/${size}x${size}/apps/xnloom.png"
  done
fi
install -d "$stage/usr/share/licenses/xnloom"
XN_PYTHON_LIB="$lib" python3 /src/packaging/notices.py /src "$stage/usr/share/licenses/xnloom/THIRD-PARTY.txt" "${compiled[@]}"
[ ! -f /src/LICENSE ] || install -m644 /src/LICENSE "$stage/usr/share/licenses/xnloom/"
rpmbuild -bb --quiet "${options[@]}" --define "_rpmdir /tmp/rpms" --define "xn_version $rpm_version" --define "xn_release $RELEASE" \
  --define "xn_python $(python3 -c 'import sys; print("%d.%d" % sys.version_info[:2])')" \
  --define "xn_license ${license:-LicenseRef-Unreleased}" --define "xn_stage $stage" /src/packaging/xnloom.spec
# An unknown macro is only a warning to rpmbuild, and a package that nobody can install.
if rpm -qp --requires --provides /tmp/rpms/*/*.rpm | grep '%{'; then echo "unexpanded macro in the package" >&2; exit 1; fi
rm -f /dist/*"$(rpm --eval %dist)".*.rpm; cp /tmp/rpms/*/*.rpm /dist/
