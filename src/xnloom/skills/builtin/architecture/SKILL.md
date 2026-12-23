---
name: architecture
description: "Design or assess the structure of a system: requirements, alternatives, data, failure and operation."
license: Apache-2.0
compatibility: "Any agent that reads the Agent Skills format. Written for xnloom 0.1 and later."
metadata:
  version: "1.0.1"
  author: Xnett
  category: Architecture
  permissions: "read"
  triggers: ["architecture", "system design", "design a system", "scalability", "microservices", "trade-off"]
---
# Architecture

1. Get the few facts that decide: what must it do, for how many, how fast, how often may it fail, what may be lost, who will run it, what exists already.
   Put a number on each, and mark guesses as guesses.
2. Describe data first: what is stored, who owns each part, what must be consistent at once and what may lag.
3. Offer two or three real alternatives, one of them the simplest that could work. Compare them on the facts from step 1, including the work of running them.
   Recommend one and say what would change your mind.
4. For every connection between parts: what happens when the other side is slow, gone, or answers twice? Time limits, retries with a limit, safe repeats.
5. How is it released, watched, backed up and restored, and how does one go back?

Start with one program and one database; split when a measured limit or a team boundary asks for it. Choose what the team knows unless there is a strong reason.
Draw at most one diagram with at most ten boxes. Write each decision down with its reason and what was turned down.
