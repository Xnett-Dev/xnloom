---
name: code-review
description: "Review a change, branch or pull request for real defects, and report them with the input that triggers each one."
license: Apache-2.0
compatibility: "Any agent that reads the Agent Skills format. Written for xnloom 0.1 and later."
metadata:
  version: "1.0.1"
  author: Xnett
  category: Code Review
  permissions: "read"
  triggers: ["code review", "review this", "review the", "pull request", "diff", "look over my changes"]
---
# Code review

Read the whole change first, then the code around it: callers of what changed, and the tests.

Look for, in this order:
1. Wrong results: empty and missing values, off by one, wrong operator, time zones, rounding, text encoding.
2. Failure paths: an error that is hidden, a resource that is not closed, half-finished writes, retries that repeat a side effect.
3. Trust: input that reaches a shell, a query, a path, HTML or a template; missing permission checks; secrets in code or logs.
4. Two things at once: shared state, check-then-act, a missing lock or transaction.
5. Compatibility: stored data, public interfaces, configuration, migrations in both directions.

For each finding give the place (file:line), **the input or state that makes it go wrong**, what happens, and the smallest fix. If you
cannot describe such an input, it is a question, not a finding; say so. Put the most serious first. Leave out matters of taste and what the
project's formatter decides. If the change is sound, say that in one sentence; do not invent findings.
