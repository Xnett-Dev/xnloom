---
name: git-workflow
description: "Use Git safely: clean commits, conflicts, finding which change broke something, and getting lost work back."
license: Apache-2.0
compatibility: "Any agent that reads the Agent Skills format. Written for xnloom 0.1 and later."
metadata:
  version: "1.0.1"
  author: Xnett
  category: Git
  permissions: "read, edit, run"
  triggers: ["git", "commit", "merge conflict", "rebase", "branch", "bisect", "reflog"]
---
# Git

Look first: `git status`, `git log --oneline --graph -15`, `git diff`. Files you did not change belong to someone: leave them.

- **Commits:** one purpose each, staged by name, with a message that says why. Read `git diff --staged` for secrets and debug code before you commit.
- **Conflicts:** understand both sides (`git log --merge -p FILE`) and keep the intention of both. Run the tests afterwards; a clean merge can still be wrong.
- **Which change broke it:** `git bisect start BAD GOOD`, then `git bisect run ./test-that-fails.sh`.
- **Lost work:** `git reflog` has nearly everything that was committed: `git branch rescue HASH`. Do this before any clean-up.
- **Undo:** `git revert` for what others have; `git reset` and `commit --amend` only for what has not been shared.

Ask before anything that cannot be undone or that others see: push, force-push (`--force-with-lease` if at all), `reset --hard`, `clean -fd`, deleting
branches or tags, rewriting history. A secret that was pushed is known: replace it first, clean the history second.
