#!/usr/bin/env bash
# Make a release candidate of the committed source: everything a public release would publish, checked, in one folder.
#   packaging/candidate.sh <version> <out folder>
#
# The out folder gets:
#   xnloom-<version>-source.tar.gz   the files of HEAD that are meant to be public (ALLOW below); no Git history
#   packages/*.rpm, packages/*.deb                   built from that archive alone, for Fedora (with the desktop app) and EL10
#   packages/xnloom.cdx.json         the list of contents (CycloneDX), scanned for known vulnerabilities
#   CHANGELOG.txt, RELEASE-NOTES.md  what changed since the last tag v*, and the notes for the release
#   SHA256SUMS                       checksums of all of the above
#   manifest.json                    {"version","commit","complete","files":[{"name","sha256","bytes"}],"checks":[{"name","ok","detail"}]}
#
# It stops (exit 1, manifest.json with the failed check) when the source holds anything that looks private: addresses of
# private networks, keys, tokens, e-mail addresses other than noreply. A maintainer's own private names (hosts, domains,
# people) are given in a file outside the repository: XNLOOM_PRIVATE_PATTERNS=<file>, one extended regular expression a line.
# Lines that must hold such text, such as tests of the redaction, are listed in packaging/candidate-allow.txt.
#
# CANDIDATE_PACKAGES=0 skips the packages and the scan; the manifest then says "complete": false.
# CANDIDATE_RELEASE sets the package release number (default 1). Needs git, podman and python3.
set -euo pipefail
[ $# -eq 2 ] || { echo "usage: $0 <version> <out folder>" >&2; exit 2; }
version=$1 out=$2
# RPM writes a pre-release as 0.2.0~dev0 or 0.2.0~rc1 so that it sorts before 0.2.0; Python writes 0.2.0.dev0 and 0.2.0rc1.
version=$(printf '%s' "$version" | sed -E 's/~dev/.dev/; s/~(a|b|rc)/\1/')
cd "$(dirname "$0")/.."
ALLOW=(.gitignore README.md SECURITY.md CHANGELOG.md CONTRIBUTING.md LICENSE NOTICE pyproject.toml src tests ui tui desktop docs evals bench packaging protocol brand)

mkdir -p "$out" && out=$(realpath "$out")
[ -z "$(ls -A "$out")" ] || { echo "$out is not empty" >&2; exit 2; }
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
checks="$work/checks.jsonl"
check() {   # name ok detail
  python3 -c 'import json, sys; print(json.dumps({"name": sys.argv[1], "ok": sys.argv[2] == "1", "detail": sys.argv[3]}))' "$1" "$2" "$3" >> "$checks"
}
manifest() {   # complete
  python3 - "$out" "$version" "$commit" "$checks" "$1" <<'PY'
import hashlib, json, sys
from pathlib import Path
out, version, commit, checks, complete = Path(sys.argv[1]), *sys.argv[2:]
files = [{"name": p.relative_to(out).as_posix(), "sha256": hashlib.sha256(p.read_bytes()).hexdigest(), "bytes": p.stat().st_size}
         for p in sorted(out.rglob("*")) if p.is_file() and p.name != "manifest.json"]
rows = [json.loads(line) for line in Path(checks).read_text().splitlines()] if Path(checks).exists() else []
(out / "manifest.json").write_text(json.dumps({"version": version, "commit": commit, "complete": complete == "1" and all(r["ok"] for r in rows),
                                               "files": files, "checks": rows}, indent=1) + "\n")
PY
}
fail() { check "$1" 0 "$2"; manifest 0; echo "candidate: $1: $2" >&2; exit 1; }

commit=$(git rev-parse HEAD)
own=$(git show "$commit:src/xnloom/__init__.py" | sed -n 's/^__version__ = "\(.*\)"/\1/p')
[ "$own" = "$version" ] || fail version "the source says $own; set __version__ in src/xnloom/__init__.py to $version and commit it"
[ -z "$(git status --porcelain -- "${ALLOW[@]}" 2>/dev/null)" ] || check uncommitted 1 "the working tree has changes; only the commit $commit is used"
check version 1 "$version at $commit"

# The archive: committed files of the allowed paths only.
present=()
for path in "${ALLOW[@]}"; do [ -n "$(git ls-tree --name-only HEAD -- "$path")" ] && present+=("$path"); done
name="xnloom-$version"
git archive --format=tar --prefix="$name/" HEAD -- "${present[@]}" | gzip -n > "$out/$name-source.tar.gz"
mkdir "$work/src" && tar -C "$work/src" -xzf "$out/$name-source.tar.gz"
left=$(git ls-tree -r --name-only HEAD | grep -cvE "^($(IFS='|'; echo "${present[*]}" | sed 's/\./\\./g'))(/|$)" || true)
check archive 1 "$(tar -tzf "$out/$name-source.tar.gz" | grep -vc '/$') files from ${#present[@]} allowed paths; $left committed files left out"

# Private data, in the archive and in what this script writes about the release.
previous=$(git describe --tags --abbrev=0 --match 'v*' 2>/dev/null || true)
git log --no-merges --format='- %s (%h)' "${previous:+$previous..}HEAD" > "$out/CHANGELOG.txt"
patterns="$work/patterns"
cat > "$patterns" <<'EOF'
(^|[^0-9.])(10\.[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}|192\.168\.[0-9]{1,3}\.[0-9]{1,3}|172\.(1[6-9]|2[0-9]|3[01])\.[0-9]{1,3}\.[0-9]{1,3})([^0-9]|$)
-----BEGIN [A-Z ]*PRIVATE KEY-----
\b(sk-[A-Za-z0-9_-]{20,}|sk-ant-[A-Za-z0-9_-]{20,}|gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}|xox[abp]-[A-Za-z0-9-]{20,}|AKIA[0-9A-Z]{16})\b
[A-Za-z0-9._%+-]+@(gmail|hotmail|outlook|yahoo|icloud|proton(mail)?)\.[a-z]{2,}
EOF
if [ -n "${XNLOOM_PRIVATE_PATTERNS:-}" ]; then
  [ -r "$XNLOOM_PRIVATE_PATTERNS" ] || fail private-data "XNLOOM_PRIVATE_PATTERNS names a file that cannot be read"
  sed -E '/^[[:space:]]*(#|$)/d' "$XNLOOM_PRIVATE_PATTERNS" >> "$patterns" || fail private-data "cannot read patterns"
fi
cp "$out/CHANGELOG.txt" "$work/src/$name/.changelog"
found=$( (cd "$work/src/$name" && grep -rnIE -f "$patterns" . || test "$?" -eq 1) | python3 -c '
import re, sys
allowed = [line.split(":", 1) for line in open(sys.argv[1]).read().splitlines() if line.strip() and not line.startswith("#")]
for hit in sys.stdin.read().splitlines():
    path, _, text = hit.removeprefix("./").partition(":")
    text = text.partition(":")[2]
    if not any(path == p and re.search(r, text) for p, r in allowed):
        print(path)' "$work/src/$name/packaging/candidate-allow.txt") || fail private-data "privacy scan failed"
[ -z "$found" ] || fail private-data "$(echo "$found" | wc -l) line(s) look private, the first: $(echo "$found" | head -3 | tr '\n' ' ')"
check private-data 1 "$(wc -l < "$patterns") patterns, none found in the archive or the changelog"

complete=1
if [ "${CANDIDATE_PACKAGES:-1}" = 0 ]; then
  complete=0
  check packages 1 "not built: CANDIDATE_PACKAGES=0"
else
  # Built from the archive, not from this working tree: what is published is what was built.
  src="$work/src/$name"
  release=${CANDIDATE_RELEASE:-1}
  (cd "$src" && packaging/build-rpm.sh "$release" fedora && packaging/build-rpm.sh "$release" el10 && packaging/build-deb.sh "$release" all) \
    > "$work/build.log" 2>&1 || fail packages "the build failed: $(tail -3 "$work/build.log" | tr '\n' ' ')"
  mkdir "$out/packages"
  for file in "$src"/dist/*.{rpm,deb}; do
    raw=${file##*/}
    asset=${raw//\~/.}
    [[ -f $file && ! -e "$out/packages/$asset" ]] || fail packages "missing package or name collision"
    cp "$file" "$out/packages/$asset"
  done
  # The desktop RPM cannot stand in for a missing core package.
  for pattern in 'xnloom-[0-9]*.el10.x86_64.rpm' {xnloom,xnloom-desktop}'-[0-9]*.fc45.x86_64.rpm' \
                 {xnloom,xnloom-desktop}'_*.'{debian13,ubuntu24.04,ubuntu26.04}_amd64.deb; do
    compgen -G "$out/packages/$pattern" >/dev/null || fail packages "missing $pattern"
  done
  [[ $(ls -1 "$out/packages" | wc -l) == 9 ]] || fail packages "unexpected package count"
  check packages 1 "three RPM and six DEB packages"
  "$src/packaging/scan.sh" "$out/packages" > "$work/scan.log" 2>&1 || fail scan "$(tail -3 "$work/scan.log" | tr '\n' ' ')"
  check scan 1 "$(tail -1 "$work/scan.log")"
fi

{
  echo "# xnloom $version"
  echo
  echo "Built from commit \`${commit:0:12}\` on $(date -u +%Y-%m-%d)."
  echo
  echo "## Changes"
  echo
  if [ -s "$out/CHANGELOG.txt" ]; then cat "$out/CHANGELOG.txt"; else echo "- No changes since the last release."; fi
  echo
  echo "## Checks"
  echo
  python3 - "$checks" <<'PY'
import json, sys
for row in map(json.loads, open(sys.argv[1])):
    print(f"- {row['name']}: {'ok' if row['ok'] else 'FAILED'}, {row['detail']}")
PY
  echo
  echo "## Install"
  echo
  if [ "$complete" = 1 ]; then
    echo "Verify SHA256SUMS, then run the command in a folder containing only the matching packages for this release."
    echo
    sed -n '/^| System | Command |$/,/^$/p' "$src/docs/installation.md"
  fi
  echo 'For a source install, follow docs/development.md in the archive. See docs/installation.md for setup and removal.'
} > "$out/RELEASE-NOTES.md"
(cd "$out" && find . -type f ! -name SHA256SUMS ! -name manifest.json -printf '%P\n' | sort | xargs sha256sum > SHA256SUMS)
(cd "$out" && sha256sum --strict -c SHA256SUMS) || fail checksums "checksum mismatch"
check checksums 1 "$(wc -l < "$out/SHA256SUMS") files"
manifest "$complete"
echo "candidate $version in $out"
