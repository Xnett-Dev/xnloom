---
name: task-recovery
description: "Resume an interrupted task, retry a failed step, or get out of a loop when the same failure repeats: check what is really done, change the approach, and escalate clearly."
license: Apache-2.0
compatibility: "Any agent that reads the Agent Skills format. Written for xnloom 0.1 and later."
metadata:
  version: "1.0.0"
  author: Xnett
  category: General
  permissions: "read, run"
  triggers: ["resume", "continue where", "pick up where", "left off", "interrupted", "retry", "same error", "keeps failing", "stuck"]
---
# Resuming and recovering a task

## Resuming
1. Read what was done: the plan and the notes kept for the task (in xnloom `update_plan` and `remember`), the conversation, and the
   repository's history (`git status`, `git log`).
2. **Check the real state against it** before acting: the files and the diff, the service, the data. Notes go stale, and "done" without
   evidence is not done.
3. Continue from the first step that is not proven done. Do not redo finished work, and do not repeat a step whose effect is already there
   (a migration, a sent message, a created resource).

## The same failure again
- Two attempts that end in the same error mean the approach is wrong, not unlucky. The same idea in other words is not a new attempt.
- Change something real: a new hypothesis with evidence (see troubleshooting), a smaller step, another place, or more diagnosis first.
- Repeat only steps that are safe to repeat. For a step that changes something, first check whether the earlier try took effect in part.
- Passing outside faults (network, a busy service): retry after a wait, a few times at most, and say that you did.

## Escalating
When the cause is outside what you may change, or you need a decision, access or information: stop and report what was tried, the
evidence for each attempt, what is ruled out, and exactly what you need. A clear stop is a good result; a silent loop is not.
