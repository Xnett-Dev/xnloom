---
name: software-development
description: "Change or add code in an existing project: find the right place, make the smallest complete change and prove that it works."
license: Apache-2.0
compatibility: "Any agent that reads the Agent Skills format. Written for xnloom 0.1 and later."
metadata:
  version: "1.0.1"
  author: Xnett
  category: Software Development
  permissions: "read, edit, run"
  triggers: ["implement", "add a feature", "refactor", "fix the bug", "change the code", "function"]
---
# Changing code in an existing project

1. Read the project's own rules first (README, CONTRIBUTING, AGENTS.md) and look at two or three files near the change. Follow their style,
   names and libraries. Do not add a library for something the project or the standard library already does.
2. Find every place that uses what you change: search for the name, and for text that builds it.
3. Write the smallest change that solves the whole problem, errors included. Leave unrelated code alone; mention it instead.
4. Add or change a test that fails without your change. Run it, then the tests around it, then the linter and type check the project uses.
5. Read your own diff once as a stranger: leftover debug lines, unhandled empty input, a comment that no longer fits.

Finish with what changed and why, how it was tested, and what you did not test. If a test fails for another reason, show that it also fails
without your change. Never weaken a test to make it pass.
