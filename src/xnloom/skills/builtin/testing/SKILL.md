---
name: testing
description: "Decide what to test and write tests that find faults and stay useful, and repair unstable ones."
license: Apache-2.0
compatibility: "Any agent that reads the Agent Skills format. Written for xnloom 0.1 and later."
metadata:
  version: "1.0.1"
  author: Xnett
  category: Testing
  permissions: "read, edit, run"
  triggers: ["unit test", "tests", "test coverage", "flaky", "end-to-end", "regression test", "test plan"]
---
# Testing

Ask what would hurt most if it broke, and test that first. Test behaviour through the public surface, so the code inside can change.

- Cases: the normal one, the limits (0, 1, many, the largest), empty and missing, malformed, repeated, at the same time, and the failure of whatever it
  depends on.
- A test for a fault must fail before the fix. Run it both ways.
- One reason to fail per test, a name that says what is expected, and data the reader sees in the test itself.
- Use the real thing where it is quick (a temporary folder, a local database). Replace only what is slow, costs money or cannot be controlled, at the edge.
- Many small tests, some across parts, a few through the whole system for the paths users take every day.

**Unstable tests** are faults in the test or the program. Wait for a condition, not a time; set the clock and the random seed; give each test its own
data; run it alone and in another order. Do not hide it behind a retry.

Report what was run, what passed and failed, and what is still not tested. Coverage shows what was never run, not what is right.
