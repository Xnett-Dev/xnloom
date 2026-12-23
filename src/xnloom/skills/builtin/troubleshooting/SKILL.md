---
name: troubleshooting
description: "Find the root cause of a fault in a methodical way when the cause is not obvious: a system that misbehaves, a failing test, a bug or an error message."
license: Apache-2.0
compatibility: "Any agent that reads the Agent Skills format. Written for xnloom 0.1 and later."
metadata:
  version: "1.1.0"
  author: Xnett
  category: Troubleshooting
  permissions: "read, run"
  triggers: ["troubleshoot", "does not work", "doesn't work", "stopped working", "intermittent", "root cause", "why does", "error", "debug", "traceback", "failing test", "stack trace"]
---
# Troubleshooting

1. **Pin it down.** What exactly happens, what should happen, since when, for whom, every time or sometimes? Get the literal error message.
2. **What changed** just before it began? Updates, configuration, certificates, data size, the clock.
3. **Cut the path in half.** List the steps from input to result and check in the middle: is it right there? Go on with the half that is wrong.
4. **One idea at a time.** Say what you expect to see if the idea is right, and look. When it is wrong, drop it and undo what you changed for it.
5. **Fix the cause.** Ask why until the answer is something that can be changed. A restart that helps is a clue, not a fix.
6. **Confirm** with the case that failed, and leave something that catches it next time: a test, a check, an alert.

Two failed ideas in a row mean the picture is wrong: go back to step 1 and collect facts. Faults that come and go are usually time-outs, races,
limits being reached, or one of several servers being different: compare a good case and a bad one line by line.

## In code
- **Read the whole failure.** The first error or failed assertion with its file, line, expected and actual value; not the last line of the output.
  A test that already failed before your change is a separate problem: note it and leave it.
- **Reproduce it** with the narrowest command that shows it, once, before you edit anything. Look at what your own change touched first
  (`git diff`); most new failures come from there.
- **Compare with something that works:** a similar function, route or test that passes. List the differences.
- **Never stack fixes.** Each attempt is one small change for one stated idea; undo it before the next one.
- **Prove the fix** with a test that fails without it, then run the tests around it. Removing or loosening a test or an assertion is not a fix.
- After three ideas that did not hold, or when the cause is outside what you may change, stop and report what you know, the evidence and
  what you ruled out. Signs of guessing: "just try", several changes at once, "probably", skipping the reproduction because the fix seems obvious.

Tell the user what you know, what you assume and what you are checking next.

The "In code" part follows ideas from the systematic-debugging skill in Jesse Vincent's superpowers collection (MIT licence); this text is written anew.
