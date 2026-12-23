---
name: verification
description: "Before saying that work is done, fixed or working: run the check that proves each claim now and report its actual result. For code, services, configuration and data changes."
license: Apache-2.0
compatibility: "Any agent that reads the Agent Skills format. Written for xnloom 0.1 and later."
metadata:
  version: "1.0.0"
  author: Xnett
  category: General
  permissions: "read, run"
  triggers: ["verify", "verification", "prove it works", "is it fixed", "make sure it works", "double-check", "confirm it works", "really works"]
---
# Verify before you say done

A claim needs evidence from after the last change. "Should work" is not a result.

1. List what you are about to claim: the tests pass, the bug is gone, the service is up, space was freed, the requirement is met.
2. For each claim pick the check that would fail if the claim were false:
   - tests pass: run them now and read the counts, not a run from before your last edit;
   - bug fixed: the case that reproduced it passes now, ideally a test that failed before the fix;
   - service is back: a request from the user's side (a page, a login, an API call), not only "active" from the service manager;
   - configuration is right: the program's own check, then a reload that succeeded;
   - space freed or limit raised: the number before and after;
   - page looks right: rendered and looked at in the sizes that matter; a build that succeeds does not show this.
3. Run it, then read the exit code and the output itself, not a summary line you expect.
4. Report what it showed: "42 passed, 0 failed", "HTTP 200 in 120 ms". When a check could not run, say so and why.

Partial results are fine: "three of four done; the fourth is untested because ..." is a good report. Never weaken or skip a test to get a
pass, and never call something verified that you only read.

The idea follows the verification-before-completion skill in Jesse Vincent's superpowers collection (MIT licence); this text is written anew.
