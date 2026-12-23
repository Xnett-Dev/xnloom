---
name: bash-scripting
description: "Write shell scripts that handle spaces, errors and repeated runs, and find faults in existing ones."
license: Apache-2.0
compatibility: "Any agent that reads the Agent Skills format. Written for xnloom 0.1 and later."
metadata:
  version: "1.0.1"
  author: Xnett
  category: Bash
  permissions: "read, edit, run"
  triggers: ["bash", "shell script", "shellcheck", "cron", ".sh"]
---
# Shell scripts

Start with `#!/usr/bin/env bash` and `set -euo pipefail`. Past about 100 lines, or with nested data, suggest Python.

- Quote every expansion: `"$file"`, `"$@"`. Keep lists in arrays: `args=(-a "$x"); cmd "${args[@]}"`.
- Walk files with `while IFS= read -r -d '' f; do ...; done < <(find . -print0)`, never by parsing `ls`.
- `set -e` does not stop on a failure inside `if`, `&&` or `local x=$(cmd)`: write `local x; x=$(cmd)`.
- Put temporary files in `tmp=$(mktemp -d)` and remove them with `trap 'rm -rf -- "$tmp"' EXIT`.
- Before `rm -rf "$dir"`, make sure it is set and what you expect: `"${dir:?}"`.
- Make a second run harmless (`mkdir -p`, `ln -sfn`, check before adding a line). Use `flock` when two runs could overlap, as in cron.
- Errors go to stderr, and the exit code says whether it worked. cron has almost no PATH and no terminal.

Check with `bash -n` and `shellcheck`, and try it on a copy with a file name that holds a space.
