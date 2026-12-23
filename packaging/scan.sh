#!/usr/bin/env bash
# What is in the built packages, and is any of it known to be vulnerable?
#   packaging/scan.sh [folder with the packages (.rpm and .deb), default dist]
# Writes xnloom.cdx.json (CycloneDX) in that folder and stops on a finding rated high or critical. The vulnerability data is
# about 5 GB; it is fetched each time and removed again.
set -euo pipefail
cd "$(dirname "$0")/.."
packages=$(realpath "${1:-dist}") work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
mkdir "$work"/{content,db}
find "$packages" \( -name '*.rpm' -o -name '*.deb' \) > "$work/packages"
[ -s "$work/packages" ] || { echo "no packages in $packages" >&2; exit 1; }
while read -r package; do     # a package that cannot be read stops the scan: it would otherwise count as clean
  into=$(mktemp -d "$work/content/$(basename "$package").XXXX")
  case $package in
    *.rpm) rpm2cpio "$package" | cpio -idm --quiet --no-absolute-filenames -D "$into" ;;
    *.deb) # an ar archive; its data.tar.* holds the files. Read here so that the host needs no dpkg.
      python3 -c '
import sys
with open(sys.argv[1], "rb") as f:
    assert f.read(8) == b"!<arch>\n", "not a .deb"
    while header := f.read(60):
        name, size = header[:16].decode().strip().rstrip("/"), int(header[48:58])
        data = f.read(size + size % 2)[:size]
        if name.startswith("data.tar"):
            sys.stdout.buffer.write(data)
            break
    else:
        sys.exit("no data.tar in the package")' "$package" > "$into.data"
      tar -xf "$into.data" --no-same-owner -C "$into" && rm "$into.data" ;;
  esac
  [ -n "$(ls -A "$into")" ] || { echo "$package is empty" >&2; exit 1; }
done < "$work/packages"
# Compiled into the programs, so only the lock files know them.
for lock in ui/package-lock.json tui/Cargo.lock desktop/Cargo.lock; do install -Dm644 "$lock" "$work/content/$lock"; done
run() { podman run --rm --security-opt label=disable -v "$work":/work "$@"; }
run docker.io/anchore/syft:v1.58.0 dir:/work/content -q -o cyclonedx-json=/work/xnloom.cdx.json
cp "$work/xnloom.cdx.json" "$packages/"
run -e GRYPE_DB_CACHE_DIR=/work/db docker.io/anchore/grype:v0.124.0 sbom:/work/xnloom.cdx.json -q --fail-on high
echo "$(grep -o '"type": *"library"' "$packages/xnloom.cdx.json" | wc -l) parts listed, none with a known vulnerability rated high or critical"
