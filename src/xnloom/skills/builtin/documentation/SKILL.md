---
name: documentation
description: "Write or improve documentation that a reader can follow: README, guides, reference, release notes."
license: Apache-2.0
compatibility: "Any agent that reads the Agent Skills format. Written for xnloom 0.1 and later."
metadata:
  version: "1.0.1"
  author: Xnett
  category: Documentation
  permissions: "read, edit"
  triggers: ["documentation", "readme", "docs", "write a guide", "changelog", "release notes", "manual"]
---
# Documentation

Decide who reads it and what they want to have done afterwards. Choose one kind: a lesson for beginners, steps for a task, facts to look up, or an
explanation of why. Do not mix them on one page.

- Start with what it is and whether the reader is in the right place. The most common task comes first.
- Steps are numbered, with one action each and what the reader should see. Commands can be copied as they stand; say where to run them.
- Check every command, option, path and default against the code. If you could not run something, say so to the user.
- Short sentences, the same word for the same thing, examples with invented names (`example.org`). No praise of the product.
- Say what goes wrong and what to do then. Mention what it cannot do.
- Say it once and link to it. Change the old text instead of adding a second version beside it.

README: what it is, a picture or example, install, first use, where to read more, licence. Release notes: what changes for the user, what they must
do, then the details.
